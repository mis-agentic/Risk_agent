# Risk v3 對外接口

Risk契約版本3.0，內嵌ERP原生ExposureReport仍為1.0.0。金額四位小數字串、價格最多八位，時間含時區。
預設由AI主線執行發布／送審，零token請指定--mode offline（demo為相容別名）。
兩模式共用本地SQLite、公司設定與格式；不要求MySQL、ERP伺服器或MCP。
AI的stdout／MCP結果外層另附run_id、status及工具統計；規範包位於policy_package，CLI --output仍輸出原生包。
AI產生的external_rules附origin=AI_RESEARCH、原文citations、applicability_conditions與可執行assertions。
正式Schema在schemas/v3_*.json；examples/v3為完整樣本。公開流程是publish_rules()及review_and_dispatch(request)。

## 第一階段：Risk → Optimization

不先接ERP／市場輸入。READY包含policy_bundle_id、policy_version／hash、company_profile_hash、
issued_at／valid_until、scope、公司設定、ERP查詢模板／欄位需求、公式、limits、外規完整來源及內規理由。
內規公式參數由實際limits產生，不讓手改數字後上下游不同。SHA-256涵蓋包但排除自身policy_hash。
目前單法人TW01、TWD、USD／EUR／JPY、六個曆月，僅deliverable_forward。

r1政策（TW-DEMO-2026-12-v3-r1）保留交換格式3.0，但明確收緊交易口徑：

- INT_CONTRACT_NOTIONAL：按exposure_key＋counterparty_id合計既有與新增本金，乘即期匯率後≤max_single_contract_ratio×D0。改trade_id／拆多腿不能重置額度。
- proposal_contract.notional_aggregation：機器可讀的分組欄位、既有／新增範圍及參數名稱；max_single_contract_ratio保留舊名稱，語意已升版。
- proposal_contract.fee_schedule：schedule_id、mode=RISK_FIXED_DEMO、currency=TWD、calculation=PER_CONTRACT、applies_to、effective_from／to、source及entries。
- entries以counterparty_id＋product指定fee_twd。source明列INTERNAL_SIMULATION、reference、rationale、is_bank_quote=false。來源與費率都納入政策雜湊。

Opt從發布包讀費率，無需新增一輪Risk輸入，也不需在送審腿加新欄位。舊包須重新發布，不可沿用舊識別或自行重算hash。

## 第二階段：Optimization → Risk

| 區塊 | 必填內容 |
|---|---|
| 識別 | contract_version=3.0、case_id、policy_bundle_id／hash、company_profile_hash |
| erp_context | request、idempotency_key、完整原生report |
| market | snapshot_id、as_of、source、TWD_PER_FOREIGN、spot_twd、各月份forward_rates |
| inventory | as_of、source、CONFIRMED_COMPLETE、cash_scope=EXCLUDED、全部既有合約 |
| proposal | proposal_id、version、solve_status、market_snapshot_id、只含新增legs、conflict_rule_ids |
| governance_evidence | 與Risk公司設定一致的程序／角色／監督／備查參照 |
| calculated_metrics | 選填，僅供對照，Risk不信任為核准依據 |
| context_hash | 固定計算依據的canonical JSON SHA-256 |

ERP request限定單法人、horizon_months=6、currencies=null、include_overdue_summary=true；
預設input模式釘選匯入JSON，檢查宣告範圍及內容一致性，不回查ERP。
審查／核准包的erp_verification為LOCAL_INPUT_SNAPSHOT、request_scope_verified=false，
evidence_level=SELF_ATTESTED_LOCAL_IMPORT，並附imported_context_sha256。
這不是ERP來源認證，只能在DEMO_PROPOSAL_TEST_ONLY及execution_allowed=false的範圍送測。
未來明確選rest／mcp，才用相同tenant重放POST /v1/exposures/analyze與冪等鍵核對正式報表。
釘選fixture是額外測試選項，不是一般離線模式的必要條件。source包含kind／reference，合成資料標SYNTHETIC_DEMO。
context_hash固定涵蓋{erp_context,market,inventory,company_profile_hash,policy_hash}，不含提案或自己。
同案只允許提案升版重算，資料改變需新案。

leg欄位：trade_id、exposure_key（TW01|2027-01|USD）、product、currency、period、direction、
notional、forward_rate_twd、fee_twd、counterparty_id。應收賣外幣、應付買外幣。
新增合約使用凍結月份的完整遠期價，既有合約保留原成交價；不是遠期點數。
禁止反向腿、跨月／跨幣別沖抵、選擇權／NDF與未知銀行。
每一筆既有與新增合約的fee_twd須精確等於Risk費率表；錯報0、低報、高報、缺來源或過期都阻擋。
費用核對失敗回FEE_VERIFICATION（含來源、實際值、應付值與差額），metrics=null，不輸出核准包。
缺費率或費率表無效回FEE_SCHEDULE。只有Risk設定明確免手續費時才能填0。
本版既有合約也採模擬費率；真實歷史費用憑證尚未串接，不接受以自陳來源取代Risk設定。

## Risk回覆與直接送測

方法回{review,delivery}。任一FAIL直接REJECT；delivery=null且沒有核准輸出。
review附review_id、decision、checks、metrics、期限、版本及required_action；
check附rule_id、欄位、實際／限額／差額、外規來源或內規理由。
check.status有PASS（該項自動檢查通過）、FAIL（必要條件失敗）、DEFERRED（後續執行階段才檢查）。
DEFERRED不能解讀為法規已通過，銀行執行許可仍為false；未知檢查階段會退回人工。
資料不可信時metrics=null。重算最多3次；同版同內容回原結果，同版改內容拒絕。
已核准、過期或變更上下文的案件不可再用。

APPROVE從DB讀回已核准內容並重驗，再由Risk輸出：
- approved_payload.json：完整規範、送審、來源與重算結果。
- manifest.json：payload實際canonical UTF-8 bytes的SHA-256，無自我引用。
- test_receipt.json：真實收集／執行／skip數、接收證據與結束碼。

位置：Risk/artifacts/outbox/<case>/<review>/。測試FAILED與業務APPROVE分開。
execution_allowed=false、DEMO_PROPOSAL_TEST_ONLY；不是銀行執行或全面法律許可。
完整法律義務、稅務及結匯分類以legal_coverage的未涵蓋範圍明列。

## 模式與共用記憶

CLI的ai／offline都輸出runtime_mode、status及execution_allowed=false；offline另外明列model_calls=0。
AI產生的有效policy_bundle_id可直接給offline審查，預整理包也可給AI排查；兩階段須用同一份Risk資料庫。
--reuse-policy只供offline發布，沿用已編譯規範，不重新呼叫模型或更新官方下載時間。
cache模式只核對本地原文；不提供線上擷取工具，不代表已檢查最新法規。live與WebSearch需各自明確啟用。
MCP／MySQL連線入口保留為選用；JSON檔交換不宣稱標準A2A。
