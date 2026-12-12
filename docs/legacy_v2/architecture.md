# 臺灣 v2 系統與資料流程

主控制器 risk_agent/taiwan_agent.py；數值及治理工具 tw_checks.py；儲存 storage.py；格式 contracts.py 與 schemas/tw_*.json。
預設 CLI 為 v2；agent.py、checks.py 與舊 examples 僅為美國 v1 回歸，不在臺灣預設流程中。

## 系統流程

```mermaid
flowchart TD
    A[ERP 原生月份報表] --> D[Risk 第一步 prepare]
    B[FX TWD即期及月份遠期報價] --> D
    C[法人背景及完整既有合約] --> D
    P[版本化臺灣模擬內規] --> D
    D -->|PREPARED 完整資料與限制| E[Optimization 求解]
    E --> F[Risk 第二步 review]
    G[內控證據與角色配置] --> F
    F -->|REVISE| E
    F -->|NEEDS_DATA| H[補資料並建立新案件]
    H --> D
    F -->|HUMAN_REVIEW| I[人工覆核]
    F -->|APPROVE 限時許可| J[export_file 重驗時效與內容]
    J --> K[核准 JSON 方案檔案]
```

不是對接銀行或 Execution 的交易許可；execution_allowed=false。Optimization 目前目錄是空的，本專案提供介面與範例，沒有修改組員專案或假稱已聯通。

## 資料流程

官方來源 → 原始快照 → 候選規則 → 適用性及內容確認 → 正式政策版本 → prepare／review。
目前官方參考已整理；部分下載入口可保存未驗證原文，無排程／自動規則生效。
現行百分比由 config/tw_policy.json 人工定義為內部模擬規則，不從法規文字捏造數字。

ERP 的 run_id、原始 input_hash 與 provenance 保存於案件，不能拿 ERP 的 hash 代替涵蓋 FX／庫存／政策的 Risk context_hash。
SQLite 保存 v1/v2 政策全文、案件全文及所有提案／審查；v2 案件用自己的版本與ID。

## 計算與邊界

D0為固定原始絕對淨曝險TWD等值。按幣別／月份檢查，避免跨月抵銷使分母被操弄。
原始月份部位、既有與新增遠期共同進入情境；不可省略既有合約。
確認資料完整性、價格口徑、同月份及方向後才計算；輸入不可信時不輸出誤導的損失數字。

門檻是教學預算，沒有歷史回測。現金與借款不含在 D0，單筆及全部契約限額也只是本案件窗口，未代表全公司總帳已覆核。
公開發行公司規範以 is_public_company 決定；模擬內規仍可對非公開發行公司採較嚴控制，但不宣稱該法自動適用。

## Agent 接入

目前是確定性控制器及工具，尚未接 LLM。未來模型可處理候選規則、證據檢索、補件與重算協作；不可跳過必要檢查或自行調高上限。
跨服務、服務認證、任務佇列、正式核准與銀行權限尚未實作。SQLite 僅供單程序串行原型。
