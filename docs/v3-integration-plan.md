# Risk Agent v3 串接調整規劃（草案）

日期：2026-12-12。基準版本：已推送的 a9b632b。本文件保留原設計規劃；v3核心已依此實作，現行操作以README及interfaces.md為準。
所有變更限定 Risk_agent；Erp_agent、Optimization_agent、mas-e2e-tests 的程式不修改、不提交。
規範包草案見 ../examples/v3/policy_package.draft.json；其中 DRAFT 狀態、空白快照雜湊不能當成正式發布資料。

## 1. 新流程與責任

啟用 → Risk 載入已確認的外規、模擬內規與公司設定 → 發布規範包給 Optimization
→ Optimization 呼叫 ERP、取得市場報價、讀取既有合約並求解
→ Optimization 一次送回「完整計算依據＋提案」
→ Risk 獨立硬性檢查
→ 不通過：直接 REJECT 並退回原因；通過：Risk 自己產出核准資料並交給 mas-e2e-tests 執行測試。

對外只有「先輸出規範」及「方案完成後匯入審查」兩個階段。
第一階段不要求 ERP、FX 或 Optimization 先送資料給 Risk；公式所需欄位直接寫在規範包。
第二階段所有依據一次附齊；不另開一輪輸入索取公式參數。
Risk 內部回查 ERP 或呼叫測試程序屬工具呼叫，不增加一輪 Agent 資料交換。
原本 prepare(ERP＋市場＋庫存) 的預先計算流程留在 v2；v3 改為 publish_rules()。
原本 review 後還需另外呼叫 export，v3 改為 review_and_dispatch() 內部自動銜接。

目前 Optimization 只有 README；以下是交付它實作的契約，不是已存在的 API。
ERP 的 MCP、REST 均已存在；Risk v3 先提供 CLI／Python 及 JSON，不假稱已完成 MCP 或標準 A2A。

## 2. 與目前 ERP 對齊

正式計算來源為 ERP ExposureReport v1.0.0，不另造一份不含品質與來源的簡化報表。

| 資料 | 已有來源 | 用法 |
|---|---|---|
| entity_id、functional_currency、currency、period | exposures[] | 法人／幣別／月份識別；鍵為 entity_id\|YYYY-MM\|currency |
| ar_open、ap_open、net_exposure、direction | exposures[] | 淨額驗算、避險方向、各桶金額 |
| source_ar_count、source_ap_count | exposures[] | 保留追溯；不把帳款件數推算成信用風險 |
| status、validation_status、data_quality_issues | 報表封套 | 僅 COMPLETED／PASSED 自動進入審查 |
| as_of_date、generated_at、horizon_months | 報表封套 | 範圍、月份與資料時效 |
| overdue_summary | 報表封套 | 明列逾期未納入避險窗口，不與未來帳款暗中沖銷 |
| run_id、provenance.input_hash、其他 provenance | 報表封套 | 綁定 ERP 正式保存的結果與來源 |

金額沿用四位小數字串；匯率最多八位小數；計算採 Decimal。不混法人、不跨月份先淨額沖銷。
預設一案 TW01、TWD 本位、完整六個月查詢窗口；保留 ERP 實際返回的月份，不解讀成固定180天。
ERP 支援的幣別集合大於本專案三幣別範圍；遇到額外幣別要拒絕並明列，不能先刪掉後計算。
沿用目前市場快照最長900秒、ERP報表生成／庫存最長3600秒、ERP截至日最多落後臺北日期1天的教學設定；未來時間也拒絕。
離線範例使用共用模擬時鐘並標示DEMO；不把過期範例當成目前仍有效的資料。

下列不是目前 ERP 月報提供的資料，不向 ERP 要求新增：
- TWD 即期與月份遠期報價：沿用 Optimization 求解本來就需取得的市場快照。
- 完整既有合約：由已確認的本地模擬庫存提供；未知不得當成空陣列。
- 公開發行身分、治理角色與程序：Risk 內的公司設定及證據參照；不得由公司名稱推論。
- 淨值、資本、年度結匯使用額、國家別、歷史波動率：目前不設依賴這些資料的硬性數學門檻。
Kyriba 現金與資金流仍為 ERP 的獨立補充資料，本版不併入 AR/AP 曝險分母。
幣別比重不是「國家曝險」；沒有交易對手國別資料，不實作國家別額度。

## 3. 外部法規：來源隨規則一起交換

匯入鏈：官方原文 → 本地快照與 SHA-256 → 條次／版本／適用條件 → 人工確認 → 發布政策版本。
抓取成功只產生候選資料；LLM 可以協助整理，不能自行使候選規則生效。
人工修訂必須保留原規則、來源定位、修改前後內容、修改理由、修訂者、時間與新版本。
官方來源無法下載時保留錯誤，不能捏造原文快照或雜湊。

每條外規至少附：
rule_id、classification、authority、title、article、source_url、law_revision_date、
effective_from（未知用 null 並保留待核對狀態）、retrieved_at、snapshot_path、snapshot_sha256、
applicability、enforcement_stage、required_evidence、automated_check、coverage_limit、review_status。
規範包內附完整來源描述；核准結果也帶同版來源清單，不能只給一個無法對照的 source_id。
鏡像／轉載來源另列 mirror_url，不冒充主管機關原站。修法日期不自動當成所有條文生效日。

本次查核到的官方依據及預計用途：

| 依據 | 轉成的控制 | 自動化邊界 |
|---|---|---|
| [取得或處分資產處理準則第19條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=19) | 檢查程序是否列明商品、契約總額及個別／全部契約損失額度 | 模擬額度由內規給定；不宣稱80%等比例來自法律 |
| [第20條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=20) | 檢查交易／確認／交割人員分離、風控部門獨立及避險評估安排 | 可核對身分欄位與安排；不能用一個參照號證明實務已執行 |
| [第21條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=21) | 檢查授權監督、異常報告與後續提報安排的證據參照 | 董事會真實決議另由人確認 |
| [第22條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=22) | 檢查備查與稽核計畫參照、保存本次決策軌跡 | 本地審查紀錄不能取代公司的法定備查／稽核作業 |

以上以臺灣一般非金融業公開發行公司的模擬情境為適用前提；條文頁顯示法規修正日2025-07-24。
[金管會原站](https://law.fsc.gov.tw/LawContent.aspx?id=FL021987)與[全國法規資料庫](https://law.moj.gov.tw/LawClass/LawAll.aspx?PCode=G0400069)一併保留供人工比對。
公司法律身分缺漏或跨境法域不明時拒絕自動核准，不自行判為不適用。
本案月份窗口的名目本金／損失預算不是全公司董事會額度；缺少全公司範圍資料時，核准包要保留這項覆核缺口。

[外匯收支或交易申報辦法](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0450009)及
[央行2024-10-30額度調整說明](https://www.cbc.gov.tw/tw/cp-432-178539-47467-1.html)
列為實際結匯階段的條件式義務：申報門檻、年度額度與排除項目需依交易分類及紀錄判斷。
本版沒有年度結匯與交易分類資料，不把遠期合約本金直接套入年度額度作為拒絕公式。
稅務／會計只附來源與待辦範圍；目前沒有適合用 ERP 月報計算的完整稅額公式，不硬加。
最終授權範圍為 DEMO_PROPOSAL_TEST_ONLY；execution_allowed 永遠 false，legal_coverage.complete=false。
法律條件無法驗證不等於全面合規；法定持續義務以 DEFERRED_TO_EXECUTION 明列，且銀行執行仍禁止。

## 4. 模擬公司內規與數學邏輯

所有係數都要可版本化調整，每條附 rationale、data_basis、calibration_status。
目前是模擬風險預算，沒有歷史回測；reason 不能冒充實證結果。

定義：i為法人／幣別／月份桶，c為幣別；N_i=AR_i-AP_i；E_i=|N_i|；
H_i=同向既有避險本金＋同向新增避險本金；S_c=凍結的TWD／外幣即期價。
D_c=Σ同幣別 E_i*S_c；D0=Σ所有桶 E_i*S_c。
R_c=Σ同幣別 (E_i-H_i)*S_c。依下列避險上限，剩餘量非負。
不同月份與幣別不先沖銷；D0固定使用避險前資料，不隨決策變動。

| 規則 | 公式／設定 | 理由 |
|---|---|---|
| 同向且不超額避險 | 0≤H_i≤0.80*E_i；N_i>0賣外幣，N_i<0買外幣；N_i=0不得新增 | 與原組內80%及測試案例對齊，保留20%金額／時序變動緩衝；包含既有部位 |
| 幣別剩餘曝險動態限額 | w_c=D_c/D0；rho_c=0.50-0.20*w_c；R_c≤rho_c*D_c | 原始曝險愈集中，該幣別要求的避險比率愈高；取代固定USD35／EUR25／JPY15 |
| 整體剩餘曝險 | ΣR_c≤0.40*D0 | 要求整體至少消除60%名目曝險，避免最低成本解為完全不避險 |
| 每一合約本金 | N_trade*S_c≤0.30*D0 | 降低單筆操作金額；不依賴 ERP 未提供的公司淨值 |
| 交易銀行集中度 | V_bank≤0.60*V_all，既有＋新增合約一併算 | 分散模擬交易對手；V_all=0時不得做除法，且仍檢查其他規則 |
| 費用預算 | Σfee_twd≤0.01*D0 | 避免費用過高；目前是整本示範組合的費用口徑，每筆只計一次 |
| 避險後情境損失 | max_s(0,-PnL_s)≤0.05*D0 | 在±10%匯率情境下控制原曝險加衍生品的總損失 |
| 商品損失 | 個別合約≤0.04*D0；衍生品整本≤0.12*D0 | 另檢查商品本身損失，避免只靠帳款抵銷隱藏極端部位 |

動態規則示例：原始曝險占比60%／30%／10%，剩餘上限分別為該幣別原始曝險的38%／44%／48%。
只有單一幣別時上限30%，即至少避險70%，仍低於80%最高避險；舊JPY15%上限不沿用。
係數0.50與0.20的理由是讓幣別最低避險率落在50%至70%，再用整體60%要求補足組合保護；
沒有根據資料宣稱這組係數為最優。80%上限的緩衝也不是從 ERP 統計估計出的事實。
原始占比由ERP淨額與市場匯率計算，不是硬編每一幣別權重，也不是未避險餘額占剩餘總額。

Optimization 可在求解前計算 D0、D_c、w_c；這些是資料參數，不是決策變數。
動態式等價於 D0*R_c≤0.50*D0*D_c-0.20*D_c^2，D0>0時可免除法；對新增避險量仍是線性限制。
Risk 使用相同公式獨立重算；不能只相信 Optimization 回傳的 calculated_metrics 或 is_compliant。
小數精度與金額邊界需一致；求解後轉四位小數再驗算，避免浮點數結果四捨五入後超限。

情境定義：每個幣別q_c∈{-0.10,+0.10}，S_cs=S_c*(1+q_c)，三幣別最多8組，同幣別各月份同衝擊。
曝險損益=N_i*(S_cs-S_c)；買外幣遠期=N_trade*(S_cs-K)；賣外幣遠期=N_trade*(K-S_cs)。
PnL_s為所有曝險與既有／新增合約損益加總後扣一次費用；個別／整本商品損失另由合約損益計算。
這是簡化到期情境損失，名稱不得寫VaR；沒有歷史分布、折現、中途保證金或路徑模型。
無可行解要回報 INFEASIBLE／衝突規則，不得放寬硬限制。0.40*10%+1%=5%只解釋預算，未保證遠期價差下必有解。
D0=0採NO_ACTION分支：不計占比、不新增合約；既有合約仍有部位則拒絕。測試可接收核准的空方案。
可接受商品維持deliverable_forward；選擇權、NDF、反向既有合約等未支援情境直接拒絕。

## 5. 三種交換資料

### A. Risk → Optimization：policy_package

包含 contract_version、policy_bundle_id、policy_version、policy_hash、company_profile_hash、
issued_at、valid_until、scope、erp_request_template、required_erp_fields、
variable_bindings、derived_variables、external_rules（含完整來源）、internal_rules（含理由）、
market_requirements、inventory_requirements、proposal_contract、delivery_contract。

首包只給公式與資料需求，不含尚未取得ERP資料所算出的限額。
實際發布狀態為READY；只有經確認的政策可發布。草案範例是DRAFT_NOT_FOR_SOLVING。
valid_until以政策生效／覆核期限決定；市場15分鐘與ERP時效在方案送回時另驗，不能混為同一種期限。

### B. Optimization → Risk：review_request（唯一一次完整匯入）

| 區塊 | 必填內容 |
|---|---|
| identity | case_id、proposal_id／version、policy_bundle_id、policy_hash、company_profile_hash |
| erp_context | 原查詢 ExposureRequest、Idempotency-Key、完整原生ExposureReport v1.0.0 |
| market | snapshot_id、as_of、TWD_PER_FOREIGN、各幣別spot_twd、每個曝險月份forward_rates、報價來源 |
| inventory | as_of、completeness、既有合約及來源；CONFIRMED_COMPLETE才接受 |
| proposal | solve_status、market_snapshot_id、僅新增的legs；每筆帶鍵、商品、方向、本金、遠期價格、費用、銀行 |
| governance_evidence | 與Risk公司設定一致的程序、授權、角色、評估／備查安排參照 |
| calculated_metrics | Optimization計算結果與使用的rule_id，供對照；不是核准依據 |
| context_hash | 完整ERP＋市場＋庫存＋公司設定識別的canonical JSON雜湊；Risk重新計算 |

ERP原查詢固定法人／窗口、include_overdue_summary=true、currencies=null，禁止用篩選後子集縮小分母。
report只含本次單一法人。Risk以受信任設定的ERP網址、同租戶授權，重放相同請求與冪等鍵核對保存結果。
ERP已有tenant+key及request_hash檢查；同鍵異參數會409。回來的run_id與完整報表必須一致，否則拒絕。
只GET報表不能證明最初未過濾幣別，因此不能用單獨GET核對取代上面的範圍檢查。
離線DEMO可使用Risk內固定且明確標示來源的fixture；無法連線不偷偷退回離線模式。
市場與庫存亦在這一包提供，不另向Risk補送一輪；其來源真偽能力與DEMO聲明一併記錄。

第一份有效送審資料才綁定案件context；同案重算只換proposal版本，不能替換ERP／報價／庫存。
政策、資料或公司設定變動需新案件；這是更換計算依據，不是增加固定的第三階段輸入。
context_hash的固定內容為{erp_context, market, inventory, company_profile_hash, policy_hash}；不含它自己、提案或回報metrics。
另外以完整review_request雜湊判斷完全重送。policy_hash對規範包排除自身policy_hash欄位後的canonical內容計算。
第一階段的policy_bundle_id採獨立識別碼，不能設成含有自身的雜湊；公司設定與發布包保存於Risk供回查。

### C. Risk → mas-e2e-tests：approved_test_bundle

Risk自行組裝，Optimization不得自行繞過Risk匯出。
包含 case_id、review_id、policy_bundle_id／hash、source_run_id、context_hash、proposal_hash、
核准的完整proposal、Risk重算metrics、逐條checks、來源與理由、原始計算依據及來源證據等級、
scope=DEMO_PROPOSAL_TEST_ONLY、legal_coverage、execution_allowed=false。
approved_payload_sha256放在外層manifest，對payload原始canonical UTF-8 bytes雜湊，避免自我引用。

不通過僅回傳REJECT收據，不建立或送出approved_test_bundle。
每條退回原因有rule_id、欄位／曝險鍵、實際值、允許值或公式、差額、來源或內規理由、required_action。
REJECT分類包括RULE_VIOLATION、MISSING_DATA、STALE_DATA、POLICY_INVALID、OUT_OF_SCOPE、INFEASIBLE。
同案最多3次不同版本審查；達上限仍REJECT並required_action=STOP_FOR_MANUAL_REVIEW。
同版同內容重送返回原收據；同版不同內容拒絕。舊版或過期核准不得送測。

## 6. 只改 Risk，如何直接交給測試端

現有mas-e2e-tests沒有Risk接收端；RISK_API_URL只是預留，完整流程與風控測試仍skip。
因此不假造HTTP網址、不聲稱把JSON放進資料夾就已被執行。

Risk內新增test_delivery.py與integration/mas_e2e/讀取／測試轉接器：
1. 審查通過後，在Risk_agent/artifacts/outbox/<case_id>/<review_id>/寫入不可覆寫的payload及manifest。
2. 測試程序由Risk啟動，工作目錄設定為設定檔中的mas-e2e-tests路徑。
3. 以RISK_APPROVED_MANIFEST環境變數傳遞Risk產物的絕對路徑。
4. 明確指定既有ERP契約測試＋Risk內的handoff測試檔給pytest收集；不修改其他repo的conftest或測試檔。
5. Risk提供的讀取器驗manifest、payload hash及Schema，再核對來源ERP與風控結論。
6. 記錄已收集／已執行／skip數、程序結束碼及Risk產物識別，回寫Risk內的test_receipt.json。
7. 原核准payload保持不變，測試收據以payload_sha256指回它，不把測試結果塞回檔案破壞原雜湊。

預設測試repo路徑為../mas-e2e-tests，ERP為../Erp_agent；路徑可設定，不改別人的硬編碼程式。
pytest的快取、bytecode與報告輸出導向Risk內；不在其他repo產生修改或新增資料。
轉接器設PYTHONDONTWRITEBYTECODE=1、pytest停用cacheprovider，結果報告指定Risk內路徑；使用同一已準備好的測試環境，不在其他repo安裝或同步依賴。
Risk內補dev測試依賴與轉接測試，只使用測試repo已存在的marker／設定。
測試不存在、全skip、未讀到本次產物、timeout或非零結束碼均為TEST_DELIVERY_FAILED，不宣稱測試通過。
risk_decision=APPROVE與test_status=PASSED／FAILED分開；測試失敗不改既有核准內容、不轉往銀行執行。
目前可驗證的是ERP契約＋Risk輸入輸出／交接；Optimization仍無實作，不能宣稱真實求解全流程已驗證。

## 7. 預計變更檔案（全部在 Risk_agent）

| 位置 | 預計調整 |
|---|---|
| config/sources.json、風控規則登錄資料 | 補條次、版本、快照、適用階段、人工修訂與來源完整性 |
| config/v3_company_profile.json、config/v3_internal_policy.json | 公司法律身分／證據參照；80%上限、動態公式、理由、模擬係數 |
| risk_agent/policy_publisher.py（新增） | 第一階段發布規範與欄位需求，無ERP前置輸入 |
| risk_agent/v3_agent.py（新增）、tw_checks.py可重用部分 | 第二階段一次接收並獨立重算；審查通過後自動送測 |
| risk_agent/erp_client.py（新增） | 使用既有ERP REST契約核對報表及請求範圍；不傳原始SQL |
| risk_agent/ingestion.py、storage.py | 來源快照、人工修訂、發布版本、案件／審查與送測紀錄；保留舊資料 |
| risk_agent/test_delivery.py、integration/mas_e2e/（新增） | Risk擁有的檔案交接與測試啟動／讀取；外部repo只讀 |
| schemas/v3_*.json、examples/v3/ | 規範包、完整送審、拒絕收據、核准測試包與manifest／receipt格式 |
| risk_agent/__main__.py、README.md、docs/ | 新增publish-rules、review-and-dispatch及白話說明；舊v2明確保留 |
| tests/、requirements-dev.txt | 80%邊界、公式、來源、重算、時效及送測失敗／成功案例 |

外規與內規同包但分類不同；classification決定證據要求，不能把內規比例寫進法律摘要。
第一輪實作先完成契約／來源與公式，再接ERP回查、審查控制器，最後完成Risk內送測轉接器。
驗收至少包含：不合格無核准產物、篡改／過期阻擋、公式與ERP欄位一致、同版重送、全skip不可報成功。
所有程式完成後再執行Risk自己的回歸；本輪只做文件及資料草案檢查，不執行外部測試、不推送。

