# 給組員的交接

目前以 JSON 檔交換即可；**不要求 MySQL、ERP 伺服器或 MCP**。只修改 Risk_agent，其他 repo 不動。
Risk 的 ai／offline 共用 3.0 格式、本地 SQLite 記憶、硬檢及送測。

## Risk 第一階段輸出

publish-rules 產生 READY 的 policy_package，包含公式、參數、ERP 欄位需求、提案格式與外規來源。
AI 自行閱讀官方原文整理；offline 讀預整理規範，或沿用已編譯的 AI 規範。
Risk 不在這個階段額外接一份 ERP 輸入。Optimization 保存 policy_bundle_id 與雜湊，之後原樣帶回。

## Optimization 要做什麼

1. 讀 READY 規範包，依模板取單法人完整六個月資料，不篩掉幣別。
2. ERP 原生 ExposureReport 維持 1.0.0；連同原 request、idempotency_key 放入 erp_context，即使目前只用檔案。
3. 取得帶來源與時間的市場報價，以及已確認完整的既有合約庫存。
4. 用現有 ERP 欄位計算 D_c、D0 與動態限制，套入全部 hard constraints；無可行解回 INFEASIBLE，不自行調高上限。
5. 一次回 v3_review_request：識別、ERP、市場、庫存、新增 legs、治理證據與 context_hash。
6. REJECT 依 required_action 修改，固定上下文最多三次升版；通過由 Risk 直接輸出並送測。

動態式為 R_c ≤ (0.50 − 0.20 × D_c / D0) × D_c。
D_c = 該幣別各月淨曝險絕對值換算 TWD 後加總；D0 是所有幣別總額；R_c 是避險後剩餘曝險。
D0 與 D_c 是求解前已知資料，等價線性式為 D0 × R_c ≤ 0.50 × D0 × D_c − 0.20 × D_c²。
80% 上限包括既有與新增合約；D0=0 走 NO_ACTION。完整變數及理由見 internal-policy-guide.md。

## r1給Opt的兩項必要調整

Risk只修改自己的repo；Opt模型需由負責組員更新：

1. 30%上限按「同exposure_key＋同counterparty_id」合計既有與新增，不再逐筆套額度。公式為sum(n_k×S_c)≤max_single_contract_ratio×D0；同銀行拆多腿仍是同組。原先可行的拆單解可能被新版Risk退回，或在核准銀行不足時無解。
2. 費用從policy_package.proposal_contract.fee_schedule讀取。依銀行與商品取得每張費用，開單變數的成本係數及輸出的fee_twd須使用相同數值。不要將500寫死或自行填0。

目前Risk費率表仍為每張500 TWD，明列模擬設定來源與有效期，非銀行報價。每張拆單各收一次，既有合約也核對。
交換格式仍為3.0、送審欄位不變；必須重新取得r1發布包。AI與offline用相同控管，AI不能放寬這兩項限制。

## 本地輸入與跨模式測試

預設 RISK_ERP_SOURCE=input，Risk 釘選匯入資料並驗格式、範圍、時效、計算及前後一致性。
不回查 ERP，因此輸出 LOCAL_INPUT_SNAPSHOT、request_scope_verified=false；只授權測試。
真實性仍由上游負責，無法以雜湊證明原始帳務完整。

AI 產生的包可直接用 offline 審查，不重花研究 token；反向也可用 AI 審查預整理包。
兩階段須用同一份 Risk 本地資料庫。範例識別不能直接搬來用，需換成當次發布包。
scripts/build_v3_examples.py --policy-package ... 可建立當前時間的合成送審範例；這不是求解器輸出。

## Risk 直接交測試端

測試端尚無 Risk 接收 API。Risk 的 test_delivery 在 mas 工作目錄收集既有 ERP 契約測試與 Risk-owned integration/mas_e2e，
經 RISK_APPROVED_MANIFEST 傳核准包；接收讀取器驗來源、雜湊並獨立重算。
產物、暫存及報告只留在 Risk，不修改 mas 的程式或快照。
部分 ERP 漂移檢查可能因目錄命名而 skip；Risk 交接必須實際執行及回傳本次證據，不能只看 exit 0。
這不是銀行交易執行，execution_allowed=false。

## 保留接口

MySQL URL、ERP REST／MCP、Risk MCP 的 .env 入口保留且預設不用。
有服務後才能明確切換及做真實連線驗證。標準 A2A 目前未實作，JSON 檔交換不冒稱 A2A。
