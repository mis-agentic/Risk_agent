# 企業外幣風控 Risk Agent

目前作業版本採「OpenAI ＋本地檔案」運作。**不需要 MySQL、ERP 伺服器或 MCP 服務。**
另提供零 token 的 offline 模式，方便先測串接、公式與退件流程。

## 兩種模式共用一套流程

~~~text
第一階段
公司設定＋內規
  ├─ AI：檢索本地官方原文 → 閱讀與引用 → 整理適用外規
  └─ offline：載入預先整理外規，或沿用已編譯的 AI 外規
        ↓
同一個發布器介面 → policy_package → Optimization

第二階段
Optimization 一次送 ERP JSON＋市場資料＋庫存＋方案＋治理證據
  ├─ AI：讀案件歷史 → 核對來源 → 檢視輸入 → 呼叫硬檢
  └─ offline：直接交給相同硬檢
        ↓
相同法規斷言＋數學重算＋版本／時效檢查
  ├─ REJECT → 退回 Optimization
  └─ APPROVE → Risk 直接封裝 → mas 測試 → 保存測試收據
~~~

AI 負責選資料、解讀、排查及說明。硬檢負責確定性判斷，AI 不能修改公司係數或跳過檢查。
offline 是測試工作流，不宣稱有 AI 自主推理。只有使用同一規範包及相同資料時，兩模式的硬檢結果才可直接比較。

記憶預設保存為 Risk 內的 SQLite 檔案 artifacts/risk/risk.sqlite，由程式自動建立，無須啟動資料庫服務。
兩模式共用它，因此可「AI 研究一次，offline 反覆驗方案」，也可用 AI 檢查預整理規範下的方案。

## 安裝與設定

~~~powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements-agent.txt
Copy-Item .env.example .env
~~~

只修改 Risk 自己的 .env。AI 模式只必填 OPENAI_API_KEY、OPENAI_MODEL；填入可使用工具與結構化輸出的模型。
其餘保留預設即可：

| 設定 | 預設行為 |
|---|---|
| RISK_DATABASE_URL | SQLite 本地檔案，免 MySQL |
| RISK_ERP_SOURCE=input | 讀一次匯入的 ERP JSON，免 ERP 服務 |
| RISK_LEGAL_SOURCE_MODE=cache | 檢索本地官方原文，免線上擷取 |
| RISK_WEB_SEARCH=false | 不啟用 OpenAI 網路搜尋工具 |
| RISK_REQUIRE_ERP_MCP=false | 不要求 MCP |

只跑 offline 時，安裝 requirements-dev.txt 即可，不需 OpenAI key 或 Agents SDK。
失敗不會自動換模式；要節省 token 請明確指定 --mode offline。

## 最快先測：零 token

~~~powershell
.venv/Scripts/python.exe -m risk_agent demo
~~~

這會共用 offline 兩階段：90% 方案退回，70% 修正方案通過，再真正執行 mas 契約與 Risk 交接測試。
資料、匯率與方案皆為合成範例；沒有呼叫 Optimization 求解器或銀行。

目前r1政策修正兩項控管：30%上限按「同部位、同銀行」合計既有與新增，拆單不增加額度；
fee_twd逐筆對照Risk隨規範包發布的模擬費率表，不能自填0。Opt所需公式與費率欄位見[交接說明](docs/handoff.md)。
原包需重新發布；AI與offline使用相同硬檢。這是公司模擬政策，500 TWD費用不是銀行報價。

## 自己跑兩階段

在 Risk_agent 目錄執行，每輪換一個新的輸出資料夾：

~~~powershell
.venv/Scripts/python.exe -m risk_agent publish-rules --mode offline --output artifacts/local/policy.json
.venv/Scripts/python.exe scripts/build_v3_examples.py --policy-package artifacts/local/policy.json --output artifacts/local/review.json
.venv/Scripts/python.exe -m risk_agent review-and-dispatch --mode offline --input artifacts/local/review.json
~~~

中間指令只是建立當前時間的合成送審範例；正式串接時由 Optimization 產生那份 JSON。
要用 AI，將兩階段指令的 --mode offline 改成 --mode ai，並完成 .env 的兩個必填欄位。
預設本來就是 ai。第一階段的 --output 保存原生 policy_package，兩模式格式一致。

已有 AI 產生的包，可以直接用 offline 審查；若要沿用研究重新發布有效包：

~~~powershell
.venv/Scripts/python.exe -m risk_agent publish-rules --mode offline --reuse-policy <原policy_bundle_id> --output artifacts/reuse/policy.json
~~~

必須使用同一份本地資料庫，原包仍有效，來源與公司／內規設定一致。
重發不代表重新查過網站，也不能規避政策有效期限或來源變更。
--mode demo 是 offline 的相容別名；--at 只供兩模式共同的模擬時鐘，不代表資料變成即時。

## 目前資料與功能的界線

- AI 模式讀的是 data/regulatory_sources 中的官方原文，不把 config/v3_external_rules.json 的預整理結論當成自主研究。
- offline 的預整理外規附來源；也能沿用 AI 真正編譯過的包，後續不再消耗模型 token。
- cache 保留原網址、下載時間及雜湊；沒有宣稱已查到最新修法。資料不足就回報，不憑模型記憶補法條。
- ERP JSON 是本地匯入證據：可檢查格式、完整性、月份、計算及前後一致性，無法證明它真的出自 ERP。
- 全部輸出 execution_allowed=false，只授權方案測試。法律未涵蓋部分／後續交易與稅務義務明確標示，不宣稱全面合規。

## 保留的選用接口

.env.example 保留 MySQL、ERP REST、ERP MCP、Risk MCP 及線上法規搜尋的入口，預設均不啟用。
後續有服務再安裝 requirements-integrations.txt 並明確設定；不因為留下 URL 就自動連線。
MCP 轉接已有隔離測試，真實服務串接待驗；標準 A2A 尚未實作。目前組員可先用 JSON 檔交換。

OpenAI 主線使用 [Agents SDK 的 function tools](https://openai.github.io/openai-agents-python/tools/)，直接呼叫本地 Python 工具，不需透過 MCP。

## 主要檔案

| 檔案 | 責任 |
|---|---|
| risk_agent/v3_cli.py | 共同入口與 ai／offline 模式選擇 |
| risk_agent/ai_runtime.py、ai_instructions.txt | AI 工具循環、排查任務與完成結果驗證 |
| risk_agent/offline_runtime.py | 零模型呼叫的同格式發布／審查 |
| risk_agent/workflow_services.py | 共用政策定位與 ERP 來源選擇 |
| risk_agent/ai_settings.py、agent_store.py | 本地預設、選用設定及 SQLite 記憶 |
| risk_agent/research.py、agent_types.py | 原文檢索、閱讀、引用及研究格式 |
| risk_agent/policy_publisher.py、ai_publisher.py | 預整理／AI 外規編譯與規範發布 |
| risk_agent/regulatory_checks.py、v3_checks.py、v3_agent.py | 法規斷言、數學硬檢、版本與輸出閘門 |
| risk_agent/erp_client.py | 預設本地快照驗證，選用 REST 轉接 |
| risk_agent/trade_controls.py | 防拆單分組口徑、Risk費率來源與每筆計費規則 |
| risk_agent/test_delivery.py、handoff_reader.py | Risk 直接送測及接收端獨立重算 |
| risk_agent/mcp_server.py | 保留的 MCP 服務入口 |
| config/agent_company_profile.json | 兩模式共用公司事實、治理證據及研究範圍 |
| config/v3_internal_policy.json | 公司內規、理由及公式參數 |
| config/v3_external_rules.json | 零 token 測試的預整理外規 |

流程白話說明見 [AI 與離線流程](docs/ai-agent-guide.md)，串接見 [接口](docs/interfaces.md) 及 [組員交接](docs/handoff.md)，數學式見 [內規說明](docs/internal-policy-guide.md)。

交換格式維持 3.0，ERP 原生報表維持 1.0.0。v3 是程式第三輪改版名稱；proposal.version 是同案修正次數，與執行模式不同。
舊 v2／v1 入口保留；本次未修改其他三個 repo，也未執行真實銀行交易。
