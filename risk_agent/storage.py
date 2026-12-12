"""本地案件記憶：政策全文、prepare 快照、review 歷史與下載來源 metadata。

唯一定義與不可覆寫由應用流程／唯一鍵維持，不是不可竄改稽核帳本。
沒有租戶授權、使用者認證或 A2A 任務表；預期單程序串行使用。
"""
import json
import sqlite3
from pathlib import Path


class Store:
    def __init__(self, path):
        """連線 SQLite 並建立案件、審查、來源快照及政策四張資料表。
        
        path 可為檔案路徑或 :memory:；此原型預期由單程序串行使用。"""
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        # 唯一鍵是最後一道寫入保護；工作流層另外提供較易理解的重送與版本錯誤。
        # request/response 保存 JSON 全文，使每次決策可重建原始輸入與輸出。
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS cases (
            case_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL,
            request_json TEXT NOT NULL, response_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS reviews (
            case_id TEXT NOT NULL, request_hash TEXT NOT NULL,
            proposal_id TEXT NOT NULL, proposal_version INTEGER NOT NULL,
            request_json TEXT NOT NULL, response_json TEXT NOT NULL,
            PRIMARY KEY(case_id, request_hash),
            UNIQUE(case_id, proposal_id, proposal_version)
        );
        CREATE TABLE IF NOT EXISTS source_snapshots (
            snapshot_id TEXT PRIMARY KEY, metadata_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS policies (
            policy_hash TEXT PRIMARY KEY, version TEXT UNIQUE NOT NULL, policy_json TEXT NOT NULL
        );
        """)

    def close(self):
        """關閉 SQLite 連線；呼叫者應在任務完成或 finally 區塊中使用。"""
        self.db.close()

    def save_policy(self, policy_hash, policy):
        """以內容雜湊及版本保存完整政策；相同內容重送不重複插入。
        
        同一 version 若對應不同雜湊則拒絕，要求修改政策時增加版本。
        保存不等於真實公司核准或發布；當次使用哪份政策由控制器建構參數決定，
        本資料表不會自行挑選最新政策，也沒有定時更新法規的能力。"""
        row = self.db.execute("SELECT policy_hash FROM policies WHERE version=?", (policy["version"],)).fetchone()
        if row and row[0] != policy_hash:
            raise ValueError("政策版本已存在且內容不同；修改政策必須增加 version")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO policies VALUES(?,?,?)", (policy_hash, policy["version"], json.dumps(policy)))

    def case(self, case_id):
        """依 case_id 讀取第一階段紀錄。
        
        找到時回傳 (request_hash, request字典, response字典)，否則回傳 None。"""
        row = self.db.execute("SELECT request_hash, request_json, response_json FROM cases WHERE case_id=?", (case_id,)).fetchone()
        return (row[0], json.loads(row[1]), json.loads(row[2])) if row else None

    def save_case(self, request_hash, request, response):
        """以交易寫入第一階段輸入、內容雜湊與限制包。
        
        只允許新增，case_id 主鍵防止覆寫；重送判斷由 RiskAgent 負責。"""
        with self.db:
            self.db.execute("INSERT INTO cases VALUES(?,?,?,?)", (request["case_id"], request_hash, json.dumps(request), json.dumps(response)))

    def reviews(self, case_id):
        """取得某案件依插入先後排列的全部審查紀錄。
        
        每筆為 (request_hash, request字典, response字典)，供重送與次數判斷。"""
        rows = self.db.execute("SELECT request_hash, request_json, response_json FROM reviews WHERE case_id=? ORDER BY rowid", (case_id,)).fetchall()
        return [(r[0], json.loads(r[1]), json.loads(r[2])) for r in rows]

    def save_review(self, request_hash, request, response):
        """以交易保存提案輸入與審查結果。
        
        案件內同一請求雜湊及同一提案 ID/版本各自唯一，避免重複寫入。"""
        p = request["proposal"]
        with self.db:
            self.db.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?)", (request["case_id"], request_hash, p["proposal_id"], p["version"], json.dumps(request), json.dumps(response)))

    def save_source(self, metadata):
        """保存來源快照的 metadata；相同 snapshot_id 已存在時保留原紀錄。
        
        只保存來源證據索引，不會啟用政策，也不表示法規適用性已確認。"""
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO source_snapshots VALUES(?,?)", (metadata["snapshot_id"], json.dumps(metadata)))

    def review_by_hash(self, request_hash):
        """依完整審查請求雜湊取得 (輸入, 結果)，找不到回傳 None。

        供 v2 匯出閘門使用；只查資料，不判斷目前是否過期或呼叫者是否有權限。
        雜湊／review_id 不應在未來遠端服務中被直接當作授權憑證。
        """
        row = self.db.execute("SELECT request_json,response_json FROM reviews WHERE request_hash=?", (request_hash,)).fetchone()
        return (json.loads(row[0]),json.loads(row[1])) if row else None
