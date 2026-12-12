# 給 ERP 與 Optimization 的 v2 串接摘要

只讀取其他組員程式；目前沒有修改 Erp_agent，也沒有在空的 Optimization_agent 建立假實作。

## ERP → 整合層 → Risk

把完整 ExposureReport 放進 erp_report。金額維持四位小數字串，保留 run_id、status、validation_status、generated_at、as_of_date、existing_hedges_included、來源與品質。
每個 Risk 案件一個法人，完整報表窗口，USD/EUR/JPY，TWD本位幣。不把 period 猜成精確到期日。
既有合約另由完整交易庫提供；UNKNOWN不得當成零。Kyriba現金不會自動扣入本版AR/AP曝險。

## Risk 第一步 → Optimization

取得 PREPARED 的 tw_phase1_output；使用 constraints 與 optimization_inputs 建模。
至少處理每桶避險90%、各幣別剩餘35/25/15%、全部剩餘40%、銀行60%、單筆本金30%、情境／商品損失與費用預算。
全部規則都是 hard constraint，若無可行解回報衝突，不得自行放寬。必要時用求解器IIS診斷。
quote價格是 TWD／外幣；完整遠期價格不是點數。負淨額買入外幣，正淨額賣出。

## Optimization → Risk 第二步

依 tw_phase2_input 傳回相同 case_id／bundle／context_hash／market_snapshot_id、提案ID與version、新增legs及governance_evidence。
不接受自行聲稱 is_compliant，也不接受沒有核准的銀行或選擇權。
REVISE可升版重算；NEEDS_DATA重建案件；HUMAN_REVIEW暫停。重算最多3次。

## 正式方案檔案輸出

只有APPROVE的review_id可交給 Risk 的 export_file 或 CLI export。輸出就是Risk固定的export_payload，不能審查後換本金、銀行、價格或版本。
匯出入口重新驗證期限、政策與雜湊；禁止舊審查、過期許可及覆寫舊檔。
Opt 若自行繞過入口寫檔，風控無法阻止，組員整合時需把該入口設為唯一輸出路徑。

此版只准模擬方案JSON，不准銀行API下單。若所謂正式匯出是「銀行可執行委託」，目前會拒絕 BANK_ORDER，須先補逐筆到期日、法遵／核准／權限／額度及執行系統後另開契約。

完整範例在 examples/tw，Schema交付時需一併提供全部tw_*.json共用依賴。
