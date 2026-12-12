# Risk 系統架構

預設只需 OpenAI；其餘資料與記憶留在本地。零 token 路徑與 AI 共用同一硬檢核心。

~~~mermaid
flowchart TD
 C[本地公司設定與內規] --> AI[AI檢索閱讀官方原文]
 C --> OFF[offline載入預整理或既有AI規範]
 RAW[附來源的官方原文快取] --> AI
 AI --> P[共同格式的規範發布]
 OFF --> P
 P --> O[Optimization取得ERP JSON與市場資料並求解]
 O --> CHOOSE{審查模式}
 CHOOSE --> A[AI查歷史與來源並檢視輸入]
 CHOOSE --> H[共同硬檢引擎]
 A --> H
 H -->|REJECT| O
 H -->|APPROVE| D[Risk封裝並直接送測]
 D --> T[mas契約加Risk交接重算]
 T --> R[保存測試收據]
 DB[(本地SQLite記憶)] --- P
 DB --- H
 DB --- R
~~~

ai_runtime 使用真正 OpenAI Agents SDK，本地 Python 函式直接作為工具，不要求 MCP。
offline_runtime 不建立模型 client，不連外部服務，輸出 model_calls=0。
兩模式可共用同一有效規範包與同一份輸入。發布與審查是同一 Agent 的兩個任務階段。

policy_publisher／ai_publisher 分別驗證預整理／AI 研究來源；workflow_services 定位政策。
v3_agent 管案件、版本、核准及輸出；v3_checks 與 regulatory_checks 實際算數字與法規斷言。
erp_client 預設釘選匯入 JSON，只證明完整性，request_scope_verified=false。
test_delivery 真正啟動 pytest，handoff_reader 檢查雜湊、綁定與數值重算。

發布定義綁定內規、公司、外規與模板；policy_hash 綁定發布包，context_hash 綁定 ERP／市場／庫存。
同案上下文固定、最多三次升版。來源變更或過期不可沿用，重發不刷新法規下載日期。
雜湊是內容一致性證據，不能證明企業帳務或文件真實性。

MySQL、ERP REST／MCP、Risk MCP 與線上法規查詢均為選用接口；標準 A2A 尚未實作。
目前沒有真實 Optimization 求解器或銀行交易；所有核准僅供 DEMO_PROPOSAL_TEST_ONLY，execution_allowed=false。
更多細節見 [白話流程](ai-agent-guide.md)、[接口](interfaces.md) 與 [交接](handoff.md)。
