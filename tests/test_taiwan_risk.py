"""臺灣 v2 兩階段與硬性匯出閘門的行為測試；不連網、不呼叫真實銀行。"""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from risk_agent.contracts import ROOT, parse_time, read_json, validate
from risk_agent.storage import Store
from risk_agent.taiwan_agent import TaiwanRiskAgent
from risk_agent.tw_demo import make_proposal


class TaiwanRiskTests(unittest.TestCase):
    """每案使用獨立資料庫與可推進的固定時鐘，覆蓋真實流程的拒絕路徑。"""

    def setUp(self):
        """載入合成 ERP 與政策，不接觸其他組員資料或正式憑證。"""
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name)/"test.sqlite")
        self.context = read_json(ROOT/"examples/tw/phase1_input.json")
        self.policy = read_json(ROOT/"config/tw_policy.json")
        self.clock = parse_time("2026-12-01T02:01:00Z")
        self.agent = TaiwanRiskAgent(self.store,self.policy,clock=lambda:self.clock)

    def tearDown(self):
        """釋放資料庫連線與本次測試的暫存檔案。"""
        self.store.close()
        self.directory.cleanup()

    def request(self, ratio="0.70", version=1):
        """用當次 prepare 結果組合正確綁定的第二階段請求。"""
        return make_proposal(self.context,self.agent.prepare(self.context),ratio,version)

    def codes(self, result):
        """取檢查代碼集合，讓測試驗證具體拒絕原因而非只看整體狀態。"""
        return {x["code"] for x in result["checks"]}

    def test_three_currencies_and_frozen_denominator(self):
        """以 TWD 等值加總絕對淨額，不能把外幣金額直接相加。"""
        result = self.agent.prepare(self.context)
        self.assertEqual(result["status"],"PREPARED")
        self.assertEqual(result["constraints"]["baseline_exposure_twd"],"20900000.0000")
        self.assertEqual(result["constraints"]["currency_residual_limits_twd"]["USD"],"7315000.0000")
        self.assertEqual(result["optimization_inputs"]["market"],self.context["market"])

    def test_joint_stress_and_exportable_demo(self):
        """驗證八種聯合情境、63萬元最差損失，以及只允許方案匯出。"""
        result = self.agent.review(self.request())
        self.assertEqual(result["decision"],"APPROVE")
        self.assertTrue(result["export_allowed"])
        self.assertFalse(result["execution_allowed"])
        self.assertEqual(len(result["metrics"]["scenarios"]),8)
        self.assertEqual(result["metrics"]["worst_stress_loss_twd"],"630000.0000")

    def test_no_hedge_and_currency_cap(self):
        """不避險時需同時檢查總曝險、USD 貢獻與情境損失。"""
        request = self.request()
        request["proposal"]["legs"] = []
        result = self.agent.review(request)
        self.assertEqual(result["decision"],"REVISE")
        self.assertTrue({"TOTAL_RESIDUAL","CURRENCY_RESIDUAL","STRESS_LOSS"} <= self.codes(result))
        self.assertFalse(result["export_allowed"])
        self.assertIsNone(result["export_payload"])

    def test_yen_cap_even_when_total_passes(self):
        """日圓主導時總殘餘30%可通過，但單幣15%貢獻仍須阻擋。"""
        row = self.context["erp_report"]["exposures"][2]
        row.update(ar_open="504000000.0000",net_exposure="500000000.0000")
        result = self.agent.review(self.request())
        self.assertIn("CURRENCY_RESIDUAL",self.codes(result))
        self.assertNotIn("TOTAL_RESIDUAL",self.codes(result))

    def test_wrong_direction(self):
        """應收不能配置買入外幣遠期；不計算失配合約的損失。"""
        request = self.request()
        request["proposal"]["legs"][0]["direction"] = "BUY_FOREIGN"
        result = self.agent.review(request)
        self.assertIn("LEG_SCOPE",self.codes(result))
        self.assertIsNone(result["metrics"])

    def test_wrong_month(self):
        """不允許把不同月份的合約當成同一到期區間。"""
        request = self.request()
        request["proposal"]["legs"][0]["period"] = "2027-02"
        self.assertIn("LEG_SCOPE",self.codes(self.agent.review(request)))

    def test_quote_price_cannot_be_invented(self):
        """新增遠期價格須對應凍結報價，不接受 Strategy 任意輸入有利價格。"""
        request = self.request()
        request["proposal"]["legs"][0]["forward_rate_twd"] = "99.0000"
        self.assertEqual(self.agent.review(request)["decision"],"NEEDS_DATA")

    def test_overhedging(self):
        """完整名目本金超過90%時，即使降低剩餘曝險也不准通過。"""
        self.assertIn("HEDGE_RATIO",self.codes(self.agent.review(self.request("0.95"))))

    def test_counterparty_limit(self):
        """同一銀行超過全部合約 TWD 名目本金60%時退回。"""
        request = self.request()
        for leg in request["proposal"]["legs"]:
            leg["counterparty_id"] = "BANK_TW_A_DEMO"
        self.assertIn("BANK_CONCENTRATION",self.codes(self.agent.review(request)))

    def test_unapproved_bank(self):
        """核准銀行名單是硬性條件，不接受任意交易對手。"""
        request = self.request()
        request["proposal"]["legs"][0]["counterparty_id"] = "UNKNOWN"
        self.assertIn("BANK_NOT_APPROVED",self.codes(self.agent.review(request)))

    def test_single_contract_limit(self):
        """把多筆美元腿合成過大單筆，即使總額不變也要檢查。"""
        request = self.request()
        request["proposal"]["legs"][0]["notional"] = "280000.0000"
        request["proposal"]["legs"].pop(1)
        self.assertIn("CONTRACT_SIZE",self.codes(self.agent.review(request)))

    def test_stress_limit_is_enforced(self):
        """以較低的模擬風險預算確認損失上限確實阻擋方案。"""
        self.policy.update(version="TW-LOW-STRESS",max_stress_loss_ratio="0.02")
        self.agent = TaiwanRiskAgent(self.store,self.policy,clock=lambda:self.clock)
        self.assertIn("STRESS_LOSS",self.codes(self.agent.review(self.request())))

    def test_contract_and_book_loss_limits(self):
        """衍生品本身的單筆及全體損失也須獨立於避險後組合檢查。"""
        self.policy.update(version="TW-LOW-LOSS",max_contract_loss_ratio="0.001",max_derivative_loss_ratio="0.001")
        self.agent = TaiwanRiskAgent(self.store,self.policy,clock=lambda:self.clock)
        self.assertTrue({"SINGLE_CONTRACT_LOSS","DERIVATIVE_BOOK_LOSS"} <= self.codes(self.agent.review(self.request())))

    def test_failed_erp_not_zero_exposure(self):
        """FAILED 報表的空金額不能被解讀成沒有風險。"""
        self.context["erp_report"].update(status="FAILED",validation_status="FAILED",exposures=[])
        result = self.agent.prepare(self.context)
        self.assertEqual(result["status"],"NEEDS_DATA")
        self.assertIsNone(result["constraints"])

    def test_partial_report_requires_human(self):
        """有未確認的排除項目時，不讓最佳化忽略帳款。"""
        self.context["erp_report"].update(status="PARTIAL",validation_status="WARNINGS")
        self.assertEqual(self.agent.prepare(self.context)["status"],"HUMAN_REVIEW")

    def test_unknown_hedges_not_empty(self):
        """沒有查到庫存不能當作確認沒有既有避險。"""
        self.context["inventory"]["completeness"] = "UNKNOWN"
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_existing_hedges_reduce_capacity(self):
        """既有合約需扣除每一月份部位的最大新增額度。"""
        existing = self.request()["proposal"]["legs"][0]
        self.context["case_id"] = "EXISTING"
        self.context["inventory"]["existing_hedges"] = [existing]
        result = self.agent.prepare(self.context)
        self.assertEqual(result["constraints"]["bucket_constraints"][0]["max_new_notional"],"220000.0000")

    def test_existing_overhedge_requires_human(self):
        """既有超限無法靠新增修復，第一階段即轉人工。"""
        existing = self.request()["proposal"]["legs"][0]
        existing["notional"] = "400000.0000"
        self.context["case_id"] = "EXISTING-OVER"
        self.context["inventory"]["existing_hedges"] = [existing]
        self.assertEqual(self.agent.prepare(self.context)["status"],"HUMAN_REVIEW")

    def test_ar_ap_consistency(self):
        """ERP 淨額必須與 AR 減 AP 相符，不只信任 JSON 欄位名。"""
        self.context["erp_report"]["exposures"][0]["net_exposure"] = "1.0000"
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_duplicate_bucket(self):
        """重複月份部位會放大分母，必須阻擋。"""
        self.context["erp_report"]["exposures"].append(deepcopy(self.context["erp_report"]["exposures"][0]))
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_mixed_entity_rejected(self):
        """同一案件不允許跨法人沖抵。"""
        self.context["erp_report"]["exposures"][0]["entity_id"] = "TW02"
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_missing_rate(self):
        """缺少外幣報價不能以零或其他幣別價格代替。"""
        self.context["market"]["quotes"].pop()
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_currency_without_policy(self):
        """新幣別需先定義風險政策，不能默認無上限。"""
        self.context["erp_report"]["exposures"][0]["currency"] = "CNY"
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_stale_and_future_market(self):
        """過期或未來的報價都不可生成可用限制包。"""
        self.context["market"]["as_of"] = "2026-12-01T03:00:00Z"
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")
        self.context["case_id"] = "STALE"
        self.context["market"]["as_of"] = "2026-12-01T00:00:00Z"
        self.assertEqual(self.agent.prepare(self.context)["status"],"NEEDS_DATA")

    def test_duty_separation(self):
        """交易人不能同時確認交易，硬性內控不可由成本最佳化覆寫。"""
        request = self.request()
        request["governance_evidence"]["personnel"]["confirmer"]["actor_id"] = "trader-demo"
        self.assertEqual(self.agent.review(request)["decision"],"HUMAN_REVIEW")

    def test_independent_risk_department(self):
        """風控角色不能與交易作業同部門。"""
        request = self.request()
        request["governance_evidence"]["personnel"]["risk_reviewer"]["department"] = "TREASURY"
        self.assertIn("RISK_INDEPENDENCE",self.codes(self.agent.review(request)))

    def test_public_company_valuation_schedule(self):
        """公開發行公司業務避險需每月至少兩次評估計畫證據。"""
        request = self.request()
        request["governance_evidence"]["hedging_reviews_per_month"] = 1
        self.assertIn("VALUATION_SCHEDULE",self.codes(self.agent.review(request)))

    def test_private_company_does_not_inherit_public_frequency(self):
        """一般公司不自動套用公開發行公司法定評估頻率。"""
        self.context["entity"]["is_public_company"] = False
        request = self.request()
        request["governance_evidence"].update(hedging_reviews_per_month=0,valuation_schedule_ref=None)
        self.assertEqual(self.agent.review(request)["decision"],"APPROVE")

    def test_missing_governance_reference(self):
        """缺少政策核准證據時不輸出許可。"""
        request = self.request()
        request["governance_evidence"]["policy_approval_ref"] = None
        self.assertFalse(self.agent.review(request)["export_allowed"])

    def test_retry_and_idempotency(self):
        """完全重送不加次數，第三次仍不合規會轉人工。"""
        request = self.request()
        request["proposal"]["legs"] = []
        first = self.agent.review(request)
        self.assertEqual(self.agent.review(request),first)
        for version in (2,3):
            request["proposal"]["version"] = version
            result = self.agent.review(request)
        self.assertEqual(result["decision"],"HUMAN_REVIEW")
        self.assertEqual(result["review_attempt"],3)

    def test_same_proposal_version_cannot_change(self):
        """已保存提案內容不可在相同版本下修改。"""
        request = self.request()
        self.agent.review(request)
        request["proposal"]["legs"][0]["fee_twd"] = "501.0000"
        with self.assertRaises(ValueError):
            self.agent.review(request)

    def test_changed_policy_blocks_old_bundle(self):
        """第一步與第二步之間的政策變動要求重建案件。"""
        request = self.request()
        changed = deepcopy(self.policy)
        changed["version"] = "TW-POLICY-NEW"
        self.agent = TaiwanRiskAgent(self.store,changed,clock=lambda:self.clock)
        self.assertIn("POLICY_CHANGED",self.codes(self.agent.review(request)))

    def test_export_uses_saved_exact_payload(self):
        """匯出檔案的 bytes 雜湊必須與資料庫核准內容相同。"""
        result = self.agent.review(self.request())
        target = Path(self.directory.name)/"approved.json"
        self.agent.export_file(result["review_id"],target)
        self.assertEqual(sha256(target.read_bytes()).hexdigest(),result["approved_payload_sha256"])
        validate("tw_export_payload",read_json(target))

    def test_export_after_expiry_is_blocked_even_on_replay(self):
        """歷史 APPROVE 重送不是新許可，匯出仍重新檢查時效。"""
        request = self.request()
        result = self.agent.review(request)
        self.clock += timedelta(minutes=30)
        self.assertEqual(self.agent.review(request),result)
        with self.assertRaises(ValueError):
            self.agent.export_file(result["review_id"],Path(self.directory.name)/"late.json")

    def test_export_rejected_review_is_blocked(self):
        """直接呼叫匯出入口也不能繞過未核准結果。"""
        request = self.request()
        request["proposal"]["legs"] = []
        result = self.agent.review(request)
        with self.assertRaises(ValueError):
            self.agent.export_file(result["review_id"],Path(self.directory.name)/"bad.json")

    def test_policy_change_blocks_export(self):
        """審查後更新政策時，舊許可不能繼續匯出。"""
        result = self.agent.review(self.request())
        changed = deepcopy(self.policy)
        changed["version"] = "TW-POLICY-AFTER-APPROVAL"
        controller = TaiwanRiskAgent(self.store,changed,clock=lambda:self.clock)
        with self.assertRaises(ValueError):
            controller.export_file(result["review_id"],Path(self.directory.name)/"changed.json")

    def test_export_cannot_overwrite(self):
        """同一許可不可覆寫既有檔案，避免靜默取代先前匯出。"""
        result = self.agent.review(self.request())
        target = Path(self.directory.name)/"approved.json"
        self.agent.export_file(result["review_id"],target)
        with self.assertRaises(FileExistsError):
            self.agent.export_file(result["review_id"],target)

    def test_review_with_expired_context(self):
        """不能拿過期限制包做新的第二步審查。"""
        request = self.request()
        self.clock += timedelta(minutes=30)
        result = self.agent.review(request)
        self.assertEqual(result["decision"],"NEEDS_DATA")
        self.assertFalse(result["export_allowed"])

    def test_bank_order_schema_forbidden(self):
        """方案檔案許可不能用來要求銀行下單。"""
        request = self.request()
        request["export_request"]["intent"] = "BANK_ORDER"
        with self.assertRaises(ValueError):
            self.agent.review(request)

    def test_numeric_money_and_option_forbidden(self):
        """v2 要求十進位字串，且未支援選擇權時不能用遠期公式代算。"""
        request = self.request()
        request["proposal"]["legs"][0]["notional"] = 140000
        with self.assertRaises(ValueError):
            self.agent.review(request)
        request["proposal"]["legs"][0].update(notional="140000.0000",product="option")
        with self.assertRaises(ValueError):
            self.agent.review(request)

    def test_full_erp_extra_fields_preserved(self):
        """ERP 的額外來源欄位可以原樣保存，不必拆壞原生報表。"""
        self.context["erp_report"]["provenance"]["source_ar_count"] = 24
        self.context["erp_report"]["provenance"]["scenario"] = "baseline"
        result = self.agent.prepare(self.context)
        self.assertEqual(result["optimization_inputs"]["erp_provenance"]["scenario"],"baseline")

    def test_v2_examples_validate(self):
        """四種 v2 輸入輸出皆可用本地 JSON Schema 驗證。"""
        for name in ("phase1_input","phase1_output","phase2_input","phase2_output"):
            validate("tw_"+name,read_json(ROOT/"examples/tw"/(name+".json")))
