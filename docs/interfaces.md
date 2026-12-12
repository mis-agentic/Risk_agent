# 臺灣 v2 兩階段交換契約

schema_version=2.0。金額必須是四位小數字串，價格最多八位小數，比率為十進位字串；數字型金額會被拒絕。時間含時區，日期採臺北曆日。舊 v1 單筆到期日／USD 本位幣契約不可混用。

## 第一步輸入：整合層 → Risk.prepare

Schema: schemas/tw_phase1_input.json；範例: examples/tw/phase1_input.json。

| 欄位 | 責任與語意 |
|---|---|
| case_id、mode | 唯一案件；本版僅 DEMO 可以取得模擬許可 |
| entity | 法人、jurisdiction=TW、functional_currency=TWD、is_public_company；不從公司名字推測法律身分 |
| erp_report | ERP ExposureReport v1.0.0 原生封套，保留 run_id、品質、來源與擴充欄位 |
| inventory | as_of、completeness、cash_scope=EXCLUDED、existing_hedges；明確確認同法人／報表窗口的全部既有合約 |
| market | snapshot_id、as_of、quote_convention=TWD_PER_FOREIGN、每幣別 spot_twd 與每月完整 forward_rates |

只有 COMPLETED/PASSED 可自動求解。PARTIAL/WARNINGS 轉人工，FAILED 補資料。驗證 ar_open-ap_open=net_exposure，禁止混法人、重複桶及超出窗口。逾期另列，現金／借款不在本版分母中。UNKNOWN 庫存不是空部位；即使已確認沒有合約也須 completeness=CONFIRMED_COMPLETE。

## 第一步輸出：Risk → Optimization

Schema: schemas/tw_phase1_output.json；範例: examples/tw/phase1_output.json。

| 欄位 | 語意 |
|---|---|
| status | PREPARED／NEEDS_DATA／HUMAN_REVIEW；只在 PREPARED 求解 |
| constraint_bundle_id、context_hash、policy_hash | 綁定完整帳務、庫存、報價、背景及政策 |
| valid_until | 所有依據中最早失效時間 |
| constraints | 每桶方向／最大新增額、原始分母、幣別與總剩餘上限、銀行／單筆／費用／情境上限 |
| optimization_inputs | 凍結 market、既有合約含成交價及費用、ERP provenance；與 bucket_constraints 一起供數學建模 |
| regulatory_obligations | 法律的條件、來源、階段及自動化範圍；不是全面合規核准 |

曝險鍵為 entity_id|YYYY-MM|currency，例如 TW01|2027-01|USD。報表按月份，不猜成月底到期日。對接銀行訂單前另需逐筆／精確日期與時序資料。

固定 D0=Σ|net_i|×spot_i；H_i=既有＋新增避險外幣本金；R_i=||net_i|-H_i|×spot_i。
同幣別 ΣR_i 不得超過其權重×D0；全部 ΣR_i≤40%×D0；每桶 H_i≤90%×|net_i|。
不是以剩餘總額、營收或全部外幣名目金額作分母。不同月份不先淨額沖抵。

銀行占比=該銀行合約 TWD 本金／全部既有＋新增合約 TWD 本金，限60%。
單合約本金≤30%×D0；單合約損失≤4%×D0；衍生品組合損失≤12%×D0；避險後損失≤5%×D0；費用≤1%×D0。
金額輸出到四位小數，通過判斷用原始 Decimal，不提供放寬容差；求解器應留最小貨幣單位緩衝。

## 第二步輸入：Optimization → Risk.review

Schema: schemas/tw_phase2_input.json；範例: examples/tw/phase2_input.json。

原樣回傳 case_id、constraint_bundle_id、context_hash。
export_request 固定 intent=HEDGING_PROPOSAL_FILE、format=JSON。
proposal 包含 proposal_id、version、market_snapshot_id、legs；legs 只放新增合約，格式如下：

```json
{
  "trade_id": "NEW-USD-A",
  "exposure_key": "TW01|2027-01|USD",
  "product": "deliverable_forward",
  "currency": "USD",
  "period": "2027-01",
  "direction": "SELL_FOREIGN",
  "notional": "140000.0000",
  "forward_rate_twd": "32.0000",
  "fee_twd": "500.0000",
  "counterparty_id": "BANK_TW_A_DEMO"
}
```

應收用 SELL_FOREIGN，應付用 BUY_FOREIGN。rate 是完整遠期價格，不是點數。新增合約須匹配第一步同月份報價；既有合約用原成交價。
未支援選擇權或 NDF，Schema 會拒絕，不會偷用遠期公式。

governance_evidence：
- policy_approval_ref、procedure_ref：政策核准與交易程序。
- liquidity_review_ref、reporting_plan_ref、register_ref：流動性覆核、申報安排、備查紀錄。
- personnel：trader、confirmer、settler、risk_reviewer 的 actor_id／department。
- hedging_reviews_per_month、valuation_schedule_ref：公開發行公司業務避險的每月至少兩次評估安排。

未知證據用 null，會阻擋匯出。本版為自陳模擬參照，不驗證真實董事會決議、檔案真偽或過去確實執行評價。交易／確認／交割採三人分離，是較嚴格的專案內控設定；風控須不同部門。

## 第二步輸出與實際匯出

Schema: schemas/tw_phase2_output.json；範例: examples/tw/phase2_output.json。

| decision | 下一步 |
|---|---|
| APPROVE | export_allowed=true，只匯出核准 payload |
| REVISE | Optimization 提高版本重算；最多3次 |
| NEEDS_DATA | ERP／FX／整合層補資料，新案件重新 prepare |
| HUMAN_REVIEW | 人工解決範圍、治理或重算上限問題 |

只有 APPROVE 有 export_payload 及 approved_payload_sha256；另有 review_id、valid_until、policy_version、proposal_hash、checks、metrics。
execution_allowed 永遠 false；authorization_scope=DEMO_PROPOSAL_FILE_ONLY；evidence_level=SELF_ATTESTED_DEMO。

Optimization 必須呼叫 TaiwanRiskAgent.export_file(review_id,path) 或 CLI export。入口從 SQLite 讀取許可，重驗期限、政策、資料時間、最新審查與實際內容 SHA-256，以 canonical JSON 寫入新檔，不覆寫舊檔。檔案 Schema 為 tw_export_payload.json。

這不是簽章或跨服務授權協議。若 Optimization 繞過閘門自行寫檔，Risk 無法從別的程序阻止它；正式整合必須將輸出權限交給閘門，再加入服務認證、證據認證及撤銷機制。

## 情境與版本

各外幣±10%，枚舉最多8組，同幣別各月份使用同一衝擊。
原始曝險損益 E×(S-S0)；BUY_FOREIGN 遠期 N×(S-K)；SELL_FOREIGN 為 N×(K-S)；合併後扣列入費用，取最差非負損失。
此為到期現金流相對 spot 基準的簡化模型，沒有折現、中途保證金、路徑風險、歷史相關性或真實市價估值。

完全重送回傳歷史結果，不延長期限。相同提案 ID/版本不可修改內容；只有 REVISE 可沿用有效案件升版。政策／資料改變需新案件；資料庫保存全文與每輪結果。
