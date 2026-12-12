# AI 與零 token 的 Risk 流程

## 作業版本需要什麼

只有 OpenAI 是 AI 模式必需的外部服務。本地原文、公司設定、ERP JSON 與自動建立的 SQLite 檔案就能完成流程。
不需要先有 MySQL、ERP API 或 MCP。offline 連 OpenAI 也不使用，適合測格式、公式與串接。

| 部分 | AI 模式 | offline 模式 |
|---|---|---|
| 第一階段外規 | AI 檢索、閱讀官方原文，判斷適用性並附引用 | 預整理規範，或已編譯的 AI 規範 |
| 第二階段排查 | AI 查歷史、查來源、檢視 JSON、呼叫硬檢 | 直接呼叫同一硬檢 |
| 公司內規／數學式 | 相同 | 相同 |
| 記憶／輸入輸出／送測 | 共用 SQLite、3.0 格式及交接閘門 | 相同 |
| 模型呼叫 | 有，輸出 model_calls | 0 |
| MySQL／MCP | 選用，不要求 | 不啟用外部服務 |

預整理規範與 AI 研究內容可能不同；若要測同一套規範，直接用 offline 審查 AI 已發布的包。
AI 不能用自己的文字取代硬檢，所以相同包及資料的數值判斷可重現。

## 第一階段：Risk 給 Optimization 規範

不用 ERP 先送一輪資料。

1. AI 用 get_context 了解台灣模擬公司、公開發行身分、交易目的、公司內規及研究範圍。
2. 自選查詢詞，用 search_regulations 搜尋已保存的官方原文。
3. read_document 閱讀段落；只有本輪真的讀到的文字可引用。
4. 說明適用條件，產生結構化法規斷言，列清衍生品治理、外匯結匯、稅務會計的涵蓋範圍。
5. publish_researched_policy 驗證引用、條件、能力與來源，編譯為 policy_package。
6. 控制器只接受工具實際產生的包識別，模型自稱完成不算 READY。

預設 cache 不提供線上擷取工具，也不啟用 WebSearch。快取缺資料就回報缺漏；之後可由人補原文，或明確切 live 更新。
公司 research_scope 只允許將本次提案測試以外的結匯／稅務階段延後，不能宣稱那些義務已通過或不適用。

offline 省略 AI 研究，用 config/v3_external_rules.json 的附來源規範，交給同一發布介面。
使用 --reuse-policy 時直接沿用已驗證的編譯結果；仍核對有效期、設定及來源，不改寫下載日期。

## 外規如何變成可檢查條件

AI 的研究包含：

- rule_id、標題與條次，以及判斷理由。
- disposition：適用、不適用、後續階段或未知。
- conditions：法域、公司身分、商品與交易目的。
- citations：官方文件識別及逐字原文。
- assertions：白名單內的檢查種類、欄位與參數。
- required_evidence、limitations：需提供什麼、尚未處理什麼。

例如 AI 讀到「人員分工」要求後，輸出 DISTINCT_ROLES；硬檢實際比較交易、確認及交割人員。
MIN_HEDGING_REVIEWS 則比較每月評估安排與規定次數。
目前另支援 EVIDENCE_PRESENT、RISK_INDEPENDENCE、LIMITS_DEFINED。
這些是受控操作，不會執行 AI 生成的任意程式或 SQL。

工具先確認「引用是否存在、條件是否符合已知公司事實、是否有可執行檢查」。
第二階段再用提案證據執行那些斷言。未知、新資料不足或不支援的要求不能直接放行。
引用相符只證明出處存在，不能保證法律解讀完全正確，legal_coverage.complete 維持 false。

## 第二階段：Optimization 方案回到 Risk

Optimization 一次送完整 v3_review_request：政策識別與雜湊、ERP 原生 JSON、匯率、庫存、新合約、治理證據及 context_hash。
Risk 不額外要求 ERP 再輸入一次。

AI 路徑：

1. get_context 取得規範、資料及提案。
2. read_case_history 讀本地先前退件原因。
3. refresh_policy_evidence 核對本地來源檔及引用；保留原下載時間，不聲稱已上網重查。
4. inspect_erp_report 核對匯入 JSON，預設不連 ERP／MCP。
5. run_hard_checks 重算公司公式、法規斷言、月份／方向、版本與期限。
6. 模型引用真正 review_id；控制器回讀並再次驗證，才封裝輸出。

offline 從第 5 項進入共同引擎，並保留相同上下文、來源、記憶與輸出限制。
REJECT 直接退回，不生成可送測核准包；APPROVE 由 Risk 直接送 mas 契約與 Risk 交接測試，保存真正收據。

## 本地匯入到底驗了什麼

ImportedERPVerifier 在 AI 接觸前釘選整份 ERP 封套，後續要求一致。
格式、完整六個月／幣別、金額、時效及提案方向仍由共同硬檢核對。
輸出證據明確標示：

~~~json
{
  "mode": "LOCAL_INPUT_SNAPSHOT",
  "request_scope_verified": false,
  "evidence_level": "SELF_ATTESTED_LOCAL_IMPORT",
  "scope_basis": "DECLARED_INPUT_NOT_SERVER_REPLAY"
}
~~~

這只能證明匯入後未被換掉，無法證明 ERP 原始帳務真實或未遭送審者事先刪減。
接收端只在 DEMO_PROPOSAL_TEST_ONLY 且 execution_allowed=false 的範圍接受。
未來 ERP 服務可用時，再明確切 rest／mcp 做來源回查。

## 哪些功能已測、哪些仍未連線

已用真正 Agents SDK Runner 加 ScriptedModel 測工具循環；測試替身不發送 OpenAI 請求，也不提供 CLI 假 AI 選項。
另驗證 offline 完整送測、AI 與 offline 交換規範及相同數值結果。
OpenAI 真實連線仍需自己的 key 與 model；隔離測試不等於真實模型法律判斷品質已驗證。

MySQL、ERP REST／MCP、Risk MCP、線上來源擷取保留為選用接口，本次不以它們作啟動前提。
標準 A2A 與實際銀行交易尚未實作。所有輸出只供測試，execution_allowed=false。
