# 臺灣公司外幣風控 Risk Agent v2

目前主流程：Aster 模擬臺灣公司、TWD 本位幣、USD／EUR／JPY 月份 AR/AP 曝險。預設 CLI 已改為 v2，舊美國 v1 程式、格式、測試與範例保留供回歸，必須顯式使用 --legacy-v1／legacy-demo。

兩階段：prepare 提供 Optimization 完整凍結資料與限制；review 在方案檔案匯出前獨立檢查並產生限時、內容綁定許可；export 從資料庫取許可後才寫入核准 JSON。這是方案檔案，不是銀行下單；execution_allowed=false。

## 執行

在 D:/Others/AgenticAI/Risk_agent 執行：

```powershell
python -m pip install -r requirements.txt
python -m risk_agent demo
python -m unittest discover -s tests -q
```

獨立演示兩階段（固定時鐘只供模擬）：

```powershell
python -m risk_agent prepare --input examples/tw/phase1_input.json --db artifacts/tw_manual.sqlite --at 2026-12-01T02:01:00Z
python -m risk_agent review --input examples/tw/phase2_input.json --db artifacts/tw_manual.sqlite --at 2026-12-01T02:01:00Z
# 將上一個輸出的 review_id 代入；不可覆寫既有檔案
python -m risk_agent export --review-id <review_id> --output artifacts/tw_manual-approved.json --db artifacts/tw_manual.sqlite --at 2026-12-01T02:01:00Z
```

省略 --at 使用實際時間，過期示範會被阻擋。--at 不是正式核准延長機制。新資料要新案件；所有金額及比率採十進位字串。

## 交付位置

| 位置 | 用途 |
|---|---|
| schemas/tw_phase1_input.json、tw_phase1_output.json | 第一步契約 |
| schemas/tw_phase2_input.json、tw_phase2_output.json | 第二步契約 |
| schemas/tw_common.json、tw_export_payload.json、tw_policy.json | 共用定義、匯出內容、政策格式 |
| examples/tw/ | 可直接交付組員的四種交換樣本與退回案例 |
| config/tw_policy.json | 版本化模擬內規 |
| config/tw_policy_rationale.json | 門檻理由、公式、限制與重新校準計畫 |
| config/sources.json | 目前臺灣官方來源；舊美國目錄為 legacy_us_sources.json |
| risk_agent/taiwan_agent.py | 兩階段控制與實際匯出閘門 |
| risk_agent/tw_checks.py | 帳務、部位、壓力、治理等確定性工具 |
| docs/interfaces.md、handoff.md | 介面及串接責任 |
| docs/architecture.md、resources.md | 流程、來源與法律適用邊界 |

美元35%、歐元25%、日圓15%是「該幣別避險後剩餘曝險 TWD 等值／原始總曝險 TWD 等值」上限。不是原始帳款比例、國家信用限額或法定比例。整體剩餘40%、每桶避險90%、壓力損失5%等均為教學風險預算，未經歷史回測或真實董事會核准。

已實作 ERP 月報接收、品質與時效、既有部位、月份／方向、集中度、最多8種聯合情境、商品損失、內控聲明、版本重送、重算上限及匯出閘門。

未實作 LLM 自主推理、全面法律適用性、證據真偽驗證、銀行交易、稅額／會計、現金／融資、選擇權／NDF、保證金及歷史波動率校準。範例假設是公開發行公司；證據全部為 SELF_ATTESTED_DEMO，不能證明真實合規。

## 生成器

依序執行 python scripts/build_tw_assets.py、python scripts/build_tw_examples.py，會覆寫 v2 Schema／政策／合成範例。舊 build_contracts.py、build_examples.py 僅維護 v1。
