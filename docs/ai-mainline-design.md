# Risk 作業版本設計

以時限內能完成的「AI＋本地資料」為主線。MySQL、MCP、ERP 線上服務只保留接口，不要求啟動。
OpenAI 透過 Agents SDK 的本地 function tools 做排查；記憶用自動建立的 SQLite 檔案。

## 共用架構

- ai_runtime：模型讀上下文、規劃原文檢索、閱讀、引用、編譯規範，以及查記憶排查方案。
- offline_runtime：以預整理或既有編譯規範代替模型研究，直接進相同發布／審查流程。
- workflow_services：兩模式都能定位已保存的預整理／AI 規範，預設選本地 ERP JSON。
- agent_store：共用政策、案件、審查與交接記憶；不需外部資料庫服務。
- v3_agent／v3_checks／regulatory_checks：兩模式共用硬檢、版本限制、數學重算及輸出閘門。
- test_delivery：合格才由 Risk 直接送測；所有產物留在 Risk。

## 兩階段

第一階段無 ERP 前置輸入。公司與內規設定 → AI 讀本地官方原文／offline 讀預整理外規
→ 驗證來源與可執行要求 → 同格式規範包 → Optimization。

第二階段只輸入一次。Optimization 回完整 ERP JSON、報價、庫存、方案與治理證據
→ AI 排查／offline 直接驗證 → 相同硬檢
→ 退回，或由 Risk 封裝送 mas 測試並保存收據。

規範包可跨模式使用，前提是同一 SQLite 記憶、包有效且定義未變。
AI 研究後，可零 token 反覆驗不同案件；同案修改仍需升版，同案固定上下文且最多三次。

## 有意保留的限制

cache 預設不連網站，不能宣稱已查最新修法；未知不可當不適用。
本地 ERP 輸入只驗完整性及宣告範圍，不能宣稱已由 ERP 認證。
offline 無自主 AI 推理，輸出 model_calls=0；AI 失敗不自動改 offline。
AI 無權改內規／數字或跳過檢查。核准只是 DEMO 方案測試，沒有銀行執行權。
未來可明確開啟 live、REST、MCP 或 MySQL；不因 .env 留有入口就自動使用。
