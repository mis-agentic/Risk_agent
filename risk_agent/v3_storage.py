"""v3 專用 SQLite 記憶；與 v1/v2 資料表分開，保存完整發布包、審查及送測收據。"""
from contextlib import contextmanager
import json
import sqlite3

from .v3_utils import risk_path


class V3Store:
    """單機串行原型的版本與案件儲存；不提供跨服務身分認證。"""

    def __init__(self, path="artifacts/v3/risk.sqlite"):
        """建立v3資料表；記憶體DB供隔離測試，檔案DB只允許在Risk內。"""
        if str(path) != ":memory:":
            path = risk_path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=30, isolation_level=None)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS v3_definitions(version TEXT PRIMARY KEY, definition_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS v3_packages(bundle_id TEXT PRIMARY KEY, package_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS v3_cases(case_id TEXT PRIMARY KEY, context_hash TEXT NOT NULL, proposal_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS v3_reviews(
          review_id TEXT PRIMARY KEY, case_id TEXT NOT NULL, proposal_id TEXT NOT NULL,
          version INTEGER NOT NULL, request_hash TEXT NOT NULL UNIQUE,
          request_json TEXT NOT NULL, result_json TEXT NOT NULL,
          UNIQUE(case_id,proposal_id,version));
        CREATE TABLE IF NOT EXISTS v3_deliveries(review_id TEXT PRIMARY KEY, receipt_json TEXT NOT NULL);
        """)

    def close(self):
        """釋放資料庫連線。"""
        self.db.close()

    @contextmanager
    def transaction(self):
        """鎖住同一DB的審查狀態直到提交，避免併發送審繞過版本與次數限制。"""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def save_package(self, package, definition_hash):
        """同一政策版本不得換定義；發布時戳不同可有不同bundle_id。"""
        row = self.db.execute("SELECT definition_hash FROM v3_definitions WHERE version=?", (package["policy_version"],)).fetchone()
        if row and row[0] != definition_hash:
            raise ValueError("相同政策版本已存在不同定義，請升版")
        self.db.execute("INSERT OR IGNORE INTO v3_definitions VALUES (?,?)", (package["policy_version"], definition_hash))
        self.db.execute("INSERT INTO v3_packages VALUES (?,?)", (package["policy_bundle_id"], json.dumps(package)))

    def package(self, bundle_id):
        """取得已發布完整規範包，未知識別回傳None。"""
        row = self.db.execute("SELECT package_json FROM v3_packages WHERE bundle_id=?", (bundle_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def history(self, case_id):
        """依審查順序取得案件完整輸入與結果。"""
        rows = self.db.execute("SELECT request_json,result_json FROM v3_reviews WHERE case_id=? ORDER BY rowid", (case_id,)).fetchall()
        return [(json.loads(a), json.loads(b)) for a, b in rows]

    def case(self, case_id):
        """讀取案件綁定的計算依據及提案識別。"""
        return self.db.execute("SELECT context_hash,proposal_id FROM v3_cases WHERE case_id=?", (case_id,)).fetchone()

    def bind_case(self, request):
        """首次有效審查才綁定案件，不改寫既有依據。"""
        self.db.execute("INSERT OR IGNORE INTO v3_cases VALUES (?,?,?)",
                        (request["case_id"], request["context_hash"], request["proposal"]["proposal_id"]))

    def save_review(self, request_hash, request, result):
        """保存每個提案版本；唯一鍵提供最後一道重送保護。"""
        self.db.execute("INSERT INTO v3_reviews VALUES (?,?,?,?,?,?,?)", (
            result["review_id"], request["case_id"], request["proposal"]["proposal_id"],
            request["proposal"]["version"], request_hash, json.dumps(request), json.dumps(result)))

    def saved_review(self, review_id):
        """由Risk自己的已保存結果取回核准資料，不相信外部自行聲稱的核准。"""
        row = self.db.execute("SELECT request_json,result_json FROM v3_reviews WHERE review_id=?", (review_id,)).fetchone()
        return (json.loads(row[0]), json.loads(row[1])) if row else None

    def delivery(self, review_id):
        """取得先前測試收據，避免相同送審重送時重跑測試。"""
        row = self.db.execute("SELECT receipt_json FROM v3_deliveries WHERE review_id=?", (review_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_delivery(self, review_id, receipt):
        """保存首次送測收據；重送不覆蓋先前結果。"""
        self.db.execute("INSERT OR IGNORE INTO v3_deliveries VALUES (?,?)", (review_id, json.dumps(receipt)))

