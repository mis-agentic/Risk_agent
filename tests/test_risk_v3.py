"""v3契約、資料真偽、數學門檻、重送與真正跨repo交接測試；只寫Risk內的暫存區。"""
from copy import deepcopy
from datetime import timedelta
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from jsonschema import Draft202012Validator

from risk_agent.contracts import ROOT, digest, parse_time, read_json, validate, write_json
from risk_agent.erp_client import ERPVerificationError, FixtureERPVerifier, RestERPVerifier
from risk_agent.handoff_reader import read_verified_handoff
from risk_agent.policy_publisher import PolicyPublisher
from risk_agent.test_delivery import TestDelivery
from risk_agent.v3_agent import V3RiskAgent
from risk_agent.v3_demo import make_request
from risk_agent.v3_sources import revise_catalog
from risk_agent.v3_storage import V3Store
from risk_agent.v3_utils import context_hash, package_hash, risk_path


class SpyDelivery(TestDelivery):
    """不啟動外部程序，只用來證明REJECT不會進入dispatch。"""

    def __init__(self, clock):
        """保存呼叫次數，回傳明確標示為測試替身的失敗收據。"""
        super().__init__(clock=clock)
        self.calls = 0

    def dispatch(self, manifest_path, evaluated_at):
        """記錄有無經過核准閘門，避免用單元測試替身冒充真正送測成功。"""
        self.calls += 1
        m = read_json(manifest_path)
        return self.failure(m["review_id"], "UNIT_TEST_SPY_NO_REAL_TEST_RUN", evaluated_at, manifest_path,
                            m["approved_payload_sha256"])


class RiskV3Tests(unittest.TestCase):
    """每個案例使用獨立DB及Risk內暫存設定；既有v2資料與其他repo不修改。"""

    def setUp(self):
        """建立固定DEMO時鐘與真正發布的規範包。"""
        base = ROOT / "artifacts/tests"
        base.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=base)
        self.directory = Path(self.temp.name)
        self.store = V3Store(":memory:")
        self.at = parse_time("2026-12-12T02:01:00Z")
        self.publisher = PolicyPublisher(self.store, clock=lambda: self.at)
        self.package = self.publisher.publish_rules()
        self.delivery = SpyDelivery(lambda: self.at)
        self.agent = V3RiskAgent(self.store, self.publisher, FixtureERPVerifier(), self.delivery, lambda: self.at)

    def tearDown(self):
        """釋放本案DB及Risk內的暫存設定。"""
        self.store.close()
        self.temp.cleanup()

    def request(self, ratio="0.70", version=1, case_id=None):
        """使用獨立case_id建立完整送審包，避免測試互相污染。"""
        return make_request(self.package, ratio, version, case_id or "T-" + uuid4().hex)

    def codes(self, result):
        """只取FAIL規則，讓測試核對攔截原因。"""
        return {c["rule_id"] for c in result["checks"] if c["status"] == "FAIL"}

    def refresh(self, request):
        """測試修改上下文後重建hash，確保仍會被真實資料／業務規則攔截。"""
        request["context_hash"] = context_hash(request)
        return request

    def publisher_with(self, policy=None, profile=None, external=None):
        """以Risk內複本測試人工調整，不覆寫正式模擬設定。"""
        values = [policy or read_json(ROOT / "config/v3_internal_policy.json"),
                  profile or read_json(ROOT / "config/v3_company_profile.json"),
                  external or read_json(ROOT / "config/v3_external_rules.json")]
        paths = []
        for index, value in enumerate(values):
            path = self.directory / (str(index) + ".json")
            write_json(path, value)
            paths.append(path)
        return PolicyPublisher(self.store, *paths, clock=lambda: self.at)

    def test_publish_without_erp_input(self):
        """第一階段不用ERP資料，仍提供完整欄位、來源、公式及理由。"""
        self.assertEqual(self.package["status"], "READY")
        self.assertEqual(package_hash(self.package), self.package["policy_hash"])
        self.assertEqual(self.package["limits"]["max_hedge_ratio"], "0.80")
        self.assertTrue(all(r["source"]["snapshot_sha256"] for r in self.package["external_rules"]))
        self.assertTrue(all(r["rationale"] for r in self.package["internal_rules"]))
        self.assertFalse(self.package["evaluation_contract"]["new_risk_input_round_required"])

    def test_all_v3_schemas_are_valid(self):
        """檢查本地契約本身及現有交換樣本，避免只測業務函式卻漏掉格式錯誤。"""
        for path in (ROOT / "schemas").glob("v3_*.json"):
            Draft202012Validator.check_schema(read_json(path))
        validate("v3_review_request", read_json(ROOT / "examples/v3/review_request.json"))
        validate("v3_policy_package", self.package)

    def test_default_approval_recomputes_financial_values(self):
        """獨立算出三幣別分母、8種情境與63萬元損失，不能信任Opt回報。"""
        request = self.request()
        request["calculated_metrics"] = {"is_compliant": True, "worst_stress_loss_twd": "0.0000"}
        result = self.agent.review(request)
        self.assertEqual(result["decision"], "APPROVE")
        self.assertEqual(result["metrics"]["baseline_exposure_twd"], "20900000.0000")
        self.assertEqual(result["metrics"]["worst_stress_loss_twd"], "630000.0000")
        self.assertEqual(len(result["metrics"]["scenarios"]), 8)

    def split_request(self, bank_a_total="200000.0000"):
        """組成逐筆均低於30%、銀行占比也合格，但美元同銀行合計超限的攻擊案例。"""
        from decimal import Decimal
        request = self.request()
        first, second = request["proposal"]["legs"][:2]
        first["notional"] = "100000.0000"
        second["notional"] = format(Decimal("280000") - Decimal(bank_a_total), ".4f")
        split = deepcopy(first)
        split.update(trade_id="USD-SPLIT", notional=format(Decimal(bank_a_total) - Decimal("100000"), ".4f"))
        request["proposal"]["legs"].append(split)
        # 調整歐元分配，確保失敗原因確實是拆單總額，而非原有60%銀行集中度。
        request["proposal"]["legs"][2]["notional"] = "50000.0000"
        request["proposal"]["legs"][3]["notional"] = "90000.0000"
        return request

    def test_split_orders_same_bucket_bank_cannot_reset_limit(self):
        """兩筆各320萬元，合計640萬元仍超過627萬元；其他限制應全部通過。"""
        request = self.split_request()
        result = self.agent.review_and_dispatch(request)
        self.assertEqual(self.codes(result["review"]), {"INT_CONTRACT_NOTIONAL"})
        self.assertIsNone(result["delivery"])
        self.assertEqual(self.delivery.calls, 0)
        check = next(c for c in result["review"]["checks"] if c["status"] == "FAIL")
        self.assertEqual(check["actual"], "6400000.0000")
        self.assertEqual(check["limit"], "6270000.0000")
        self.assertEqual(check["field"], "TW01|2027-01|USD|BANK_TW_A_DEMO")

    def test_existing_and_proposed_split_orders_share_one_limit(self):
        """將其中一筆移到既有庫存，不能取得另一份30%額度。"""
        request = self.split_request()
        old = request["proposal"]["legs"].pop()
        old["trade_id"] = "OLD-USD-SPLIT"
        request["inventory"]["existing_hedges"] = [old]
        result = self.agent.review(self.refresh(request))
        self.assertEqual(self.codes(result), {"INT_CONTRACT_NOTIONAL"})

    def test_group_limit_exact_boundary_and_smallest_currency_excess(self):
        """同組總額恰好30%可過，多0.0001美元即退回，不能依顯示精度放寬。"""
        self.assertEqual(self.agent.review(self.split_request("195937.5000"))["decision"], "APPROVE")
        result = self.agent.review(self.split_request("195937.5001"))
        self.assertEqual(self.codes(result), {"INT_CONTRACT_NOTIONAL"})

    def test_valid_split_below_group_limit_is_still_allowed(self):
        """允許合理拆單，但同組合計不變，新增一筆必須另計費500元。"""
        request = self.request()
        split = deepcopy(request["proposal"]["legs"][0])
        split.update(trade_id="VALID-SPLIT", notional="70000.0000")
        request["proposal"]["legs"][0]["notional"] = "70000.0000"
        request["proposal"]["legs"].append(split)
        result = self.agent.review(request)
        self.assertEqual(result["decision"], "APPROVE")
        self.assertEqual(result["metrics"]["fees_twd"], "3500.0000")
        self.assertEqual(result["metrics"]["position_bank_notionals_twd"]["TW01|2027-01|USD|BANK_TW_A_DEMO"], "4480000.0000")

    def test_fee_zero_underreport_and_overreport_are_rejected(self):
        """不能用自填0或其他金額降低費用及損失；高報也不冒充已核對。"""
        for fee in ("0.0000", "0.0001", "499.9999", "500.0001", "999.0000"):
            with self.subTest(fee=fee):
                request = self.request()
                request["proposal"]["legs"][0]["fee_twd"] = fee
                result = self.agent.review_and_dispatch(request)
                self.assertIn("FEE_VERIFICATION", self.codes(result["review"]))
                self.assertIsNone(result["review"]["metrics"])
                self.assertIsNone(result["delivery"])
        self.assertEqual(self.delivery.calls, 0)

    def test_existing_fee_is_also_checked_against_risk_schedule(self):
        """既有庫存的自填免費同樣阻擋，不能只核對新增腿。"""
        request = self.request()
        old = request["proposal"]["legs"].pop(0)
        old.update(trade_id="OLD-FREE", fee_twd="0.0000")
        request["inventory"]["existing_hedges"] = [old]
        result = self.agent.review(self.refresh(request))
        self.assertIn("FEE_VERIFICATION", self.codes(result))

    def test_fee_checks_include_risk_source_and_expected_value(self):
        """費用審查回傳來源、實際值、應付值及差額，供Opt與人工修正。"""
        request = self.request()
        request["proposal"]["legs"][0]["fee_twd"] = "0.0000"
        result = self.agent.review(request)
        item = next(c for c in result["checks"] if c["rule_id"] == "FEE_VERIFICATION" and c["status"] == "FAIL")
        self.assertEqual(item["limit"], "500.0000")
        self.assertEqual(item["difference"], "-500.0000")
        self.assertEqual(item["sources"][0]["kind"], "INTERNAL_SIMULATION")
        self.assertFalse(item["sources"][0]["is_bank_quote"])

    def test_fee_is_policy_driven_including_explicit_zero_fee(self):
        """費率可由Risk改版；不把500寫死，也不禁止Risk明確核准的模擬免手續費。"""
        for fee in ("0.0000", "750.0000", "50000.0000"):
            with self.subTest(fee=fee):
                policy = read_json(ROOT / "config/v3_internal_policy.json")
                policy["version"] += "-fee-" + fee.replace(".", "_")
                policy["fee_schedule"]["schedule_id"] += "-" + fee.replace(".", "_")
                for entry in policy["fee_schedule"]["entries"]:
                    entry["fee_twd"] = fee
                publisher = self.publisher_with(policy=policy)
                package = publisher.publish_rules()
                agent = V3RiskAgent(self.store, publisher, FixtureERPVerifier(), self.delivery, lambda: self.at)
                result = agent.review(make_request(package, case_id="FEE-" + uuid4().hex))
                self.assertNotIn("FEE_VERIFICATION", self.codes(result))
                self.assertEqual(result["metrics"]["fees_twd"], {"0.0000": "0.0000", "750.0000": "4500.0000", "50000.0000": "300000.0000"}[fee])
                self.assertEqual(result["decision"], "REJECT" if fee == "50000.0000" else "APPROVE")
                if fee == "50000.0000":
                    self.assertIn("INT_FEE_BUDGET", self.codes(result))

    def test_invalid_fee_schedules_and_old_notional_policy_cannot_publish(self):
        """缺費率、重複項目、過期或退回逐筆口徑時，不產生READY規範。"""
        for mutation in (
            lambda p: p.pop("fee_schedule"),
            lambda p: p["fee_schedule"].update(entries=[]),
            lambda p: p["fee_schedule"]["entries"].append(deepcopy(p["fee_schedule"]["entries"][0])),
            lambda p: p["fee_schedule"].update(effective_to="2026-12-11T00:00:00Z"),
            lambda p: p["rules"][3].pop("aggregation"),
        ):
            policy = read_json(ROOT / "config/v3_internal_policy.json")
            policy["version"] += "-invalid-" + uuid4().hex[:8]
            mutation(policy)
            with self.assertRaises(ValueError):
                self.publisher_with(policy=policy).publish_rules()

    def test_fee_schedule_expiry_caps_package_lifetime(self):
        """規範包不能比費率表更長壽，送審時也會再次確認費率有效。"""
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["version"] += "-short-fee"
        expiry = self.at + timedelta(seconds=30)
        policy["fee_schedule"]["effective_to"] = expiry.isoformat()
        package = self.publisher_with(policy=policy).publish_rules()
        self.assertEqual(parse_time(package["valid_until"]), expiry)

    def test_bank_specific_fees_are_used_by_demo_and_verifier(self):
        """兩銀行費率不同時依銀行計費，不接受全腿都填同一個常數。"""
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["version"] += "-bank-fees"
        policy["fee_schedule"]["entries"][0]["fee_twd"] = "750.0000"
        publisher = self.publisher_with(policy=policy)
        package = publisher.publish_rules()
        request = make_request(package, case_id="BANK-FEE-" + uuid4().hex)
        agent = V3RiskAgent(self.store, publisher, FixtureERPVerifier(), self.delivery, lambda: self.at)
        result = agent.review(request)
        self.assertEqual(result["decision"], "APPROVE")
        self.assertEqual(result["metrics"]["fees_twd"], "3750.0000")

    def test_80_percent_is_allowed_but_any_excess_rejected(self):
        """在其他限制均滿足的組合中，精確驗證80%而非浮點容差。"""
        self.assertEqual(self.agent.review(self.request("0.80"))["decision"], "APPROVE")
        result = self.agent.review(self.request("0.8001"))
        self.assertIn("INT_HEDGE_CAP", self.codes(result))

    def test_deferred_law_is_not_reported_as_passed(self):
        """實際結匯階段的義務須顯示待查，不能冒充本次法規已通過。"""
        result = self.agent.review(self.request())
        item = next(c for c in result["checks"] if c["rule_id"] == "TW_CBC_SETTLEMENT_OBLIGATIONS")
        self.assertEqual(item["status"], "DEFERRED")
        self.assertEqual(item["required_action"], "REVIEW_AT_EXECUTION_STAGE")
        self.assertEqual(result["decision"], "APPROVE")
        self.assertFalse(result["execution_allowed"])

    def test_unknown_legal_stage_is_rejected(self):
        """人工改成尚未實作的階段時需退回，不能因未命中分支就自動通過。"""
        external = read_json(ROOT / "config/v3_external_rules.json")
        external["rules"][0]["enforcement_stage"] = "UNKNOWN_STAGE"
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["version"] += "-unknown-stage"
        publisher = self.publisher_with(policy=policy, external=external)
        package = publisher.publish_rules()
        agent = V3RiskAgent(self.store, publisher, FixtureERPVerifier(), self.delivery, lambda: self.at)
        result = agent.review(make_request(package, case_id="T-unknown-stage"))
        self.assertEqual(result["decision"], "REJECT")
        self.assertIn("TW_FSC_19_PROGRAM_LIMITS", self.codes(result))

    def test_dynamic_currency_cap_has_independent_effect(self):
        """美元60%避險仍違反動態集中度，其他幣別80%不能把這項違規洗掉。"""
        request = self.request("0.80")
        for leg in request["proposal"]["legs"]:
            if leg["currency"] == "USD":
                leg["notional"] = "120000.0000"
        result = self.agent.review(request)
        self.assertIn("INT_DYNAMIC_CURRENCY_RESIDUAL", self.codes(result))
        self.assertNotIn("INT_TOTAL_RESIDUAL", self.codes(result))

    def test_reject_never_exports_or_dispatches(self):
        """超限只回拒絕收據，不建立核准檔案也不呼叫送測器。"""
        request = self.request("0.90")
        result = self.agent.review_and_dispatch(request)
        self.assertEqual(result["review"]["decision"], "REJECT")
        self.assertIsNone(result["delivery"])
        self.assertEqual(self.delivery.calls, 0)
        self.assertFalse((ROOT / "artifacts/outbox" / request["case_id"]).exists())

    def test_input_formats_and_products_are_hard_rejected(self):
        """數字型金額、選擇權與被篩選的查詢都在送審格式層阻擋。"""
        for mutation in (
            lambda r: r["proposal"]["legs"][0].update(notional=140000),
            lambda r: r["proposal"]["legs"][0].update(product="option"),
            lambda r: r["erp_context"]["request"].update(currencies=["USD"]),
            lambda r: r["market"].update(as_of="not-a-timestamp"),
        ):
            request = self.request()
            mutation(request)
            self.assertIn("INPUT_SCHEMA", self.codes(self.agent.review(request)))

    def test_unsupported_currency_is_not_dropped(self):
        """ERP出現CNY要拒絕，不能刪掉後用較小分母繼續求解。"""
        request = self.request()
        request["erp_context"]["report"]["exposures"][0]["currency"] = "CNY"
        self.assertIn("INPUT_SEMANTICS", self.codes(self.agent.review(self.refresh(request))))

    def test_direction_bank_and_duplicate_ids(self):
        """驗證反向避險、未知銀行及跨腿重複ID均不能放行。"""
        for mutate, code in (
            (lambda r: r["proposal"]["legs"][0].update(direction="BUY_FOREIGN"), "LEG_SCOPE"),
            (lambda r: r["proposal"]["legs"][0].update(counterparty_id="UNKNOWN_BANK"), "BANK_NOT_APPROVED"),
            (lambda r: r["proposal"]["legs"][1].update(trade_id=r["proposal"]["legs"][0]["trade_id"]), "TRADE_IDS"),
        ):
            request = self.request()
            mutate(request)
            self.assertIn(code, self.codes(self.agent.review(request)))

    def test_stale_and_future_data(self):
        """市場過期及未來時間都直接退回，不增加一輪Risk補件輸入。"""
        request = self.request()
        self.at += timedelta(minutes=16)
        self.assertIn("MARKET_TIME", self.codes(self.agent.review(request)))
        self.at -= timedelta(minutes=16)
        request["market"]["as_of"] = (self.at + timedelta(minutes=1)).isoformat()
        self.assertIn("MARKET_TIME", self.codes(self.agent.review(self.refresh(request))))

    def test_partial_report_and_unknown_inventory(self):
        """報表品質與庫存完整性不能以空陣列掩蓋。"""
        for mutate, code in (
            (lambda r: r["erp_context"]["report"].update(status="PARTIAL", validation_status="WARNINGS"), "ERP_PARTIAL"),
            (lambda r: r["inventory"].update(completeness="UNKNOWN"), "INVENTORY_UNKNOWN"),
        ):
            request = self.request()
            mutate(request)
            self.assertIn(code, self.codes(self.agent.review(self.refresh(request))))

    def test_duplicate_bucket_and_missing_forward_month(self):
        """月份桶唯一性與完整遠期價缺漏在任何數值核准前攔截。"""
        request = self.request()
        request["erp_context"]["report"]["exposures"].append(deepcopy(request["erp_context"]["report"]["exposures"][0]))
        self.assertIn("INPUT_SEMANTICS", self.codes(self.agent.review(self.refresh(request))))
        request = self.request()
        request["market"]["quotes"][0]["forward_rates"] = []
        self.assertIn("INPUT_SEMANTICS", self.codes(self.agent.review(self.refresh(request))))

    def test_erp_tampering_is_not_fixed_by_rehashing(self):
        """更改ERP金額且更新context_hash仍須遭釘選來源核對拒絕。"""
        request = self.request()
        row = request["erp_context"]["report"]["exposures"][0]
        row.update(ar_open="1200100.0000", net_exposure="400100.0000")
        self.assertIn("ERP_VERIFICATION", self.codes(self.agent.review(self.refresh(request))))

    def test_existing_hedges_are_counted(self):
        """已有35%加新增70%須超限，不能只檢查新增本金。"""
        request = self.request()
        old = deepcopy(request["proposal"]["legs"][0])
        old["trade_id"] = "OLD-USD"
        request["inventory"]["existing_hedges"] = [old]
        self.assertIn("INT_HEDGE_CAP", self.codes(self.agent.review(self.refresh(request))))

    def test_same_version_different_content_rejected(self):
        """同版修改內容不會覆寫歷史；相同內容重送則回相同收據。"""
        request = self.request("0.90")
        first = self.agent.review(request)
        self.assertEqual(self.agent.review(request), first)
        request["proposal"]["legs"][0]["notional"] = "180001.0000"
        self.assertIn("VERSION_REUSED", self.codes(self.agent.review(request)))

    def test_case_cannot_switch_market_context(self):
        """升版只允許重算提案，不得悄悄改市場或原始分母。"""
        request = self.request("0.90")
        self.agent.review(request)
        request["proposal"]["version"] = 2
        request["market"]["quotes"][0]["spot_twd"] = "33.0000"
        self.assertIn("CASE_CONTEXT_CHANGED", self.codes(self.agent.review(self.refresh(request))))

    def test_maximum_three_attempts(self):
        """第三次仍不符即停止，自動流程不能無限退回或調高額度。"""
        case_id = "T-" + uuid4().hex
        for version in (1, 2, 3):
            result = self.agent.review(self.request("0.90", version, case_id))
        self.assertEqual(result["required_action"], "STOP_FOR_MANUAL_REVIEW")
        self.assertIn("CASE_CLOSED", self.codes(self.agent.review(self.request("0.90", 4, case_id))))

    def test_approved_case_is_closed(self):
        """已核准的案件不可再用更高版本替換方案。"""
        request = self.request()
        self.agent.review(request)
        request["proposal"]["version"] = 2
        self.assertIn("CASE_CLOSED", self.codes(self.agent.review(request)))

    def test_solver_infeasible_never_approved(self):
        """即使腿看似合格，求解器回報無解也不能轉成已核准結果。"""
        request = self.request()
        request["proposal"]["solve_status"] = "INFEASIBLE"
        self.assertIn("SOLVER_STATUS", self.codes(self.agent.review(request)))

    def test_zero_exposure_no_action_without_division(self):
        """空曝險且無既有合約可以核准NO_ACTION，不發生除零。"""
        request = self.request()
        request["erp_context"]["report"]["exposures"] = []
        request["proposal"].update(solve_status="NO_ACTION", legs=[])
        fixture = self.directory / "zero.json"
        write_json(fixture, request["erp_context"])
        self.agent.erp_verifier = FixtureERPVerifier(fixture)
        result = self.agent.review(self.refresh(request))
        self.assertEqual(result["decision"], "APPROVE")
        self.assertEqual(result["metrics"]["baseline_exposure_twd"], "0.0000")

    def test_unknown_and_changed_policy_binding(self):
        """規範包須由Risk保存，外部自製識別或hash不能使用。"""
        request = self.request()
        request["policy_hash"] = "0" * 64
        self.assertIn("POLICY_BINDING", self.codes(self.agent.review(request)))
        request["policy_bundle_id"] = "missing-package"
        self.assertIn("UNKNOWN_POLICY_BUNDLE", self.codes(self.agent.review(request)))

    def test_unverified_sources_and_missing_rationale_block_publish(self):
        """未驗證原文與無理由內規都不能進入可求解的發布包。"""
        external = read_json(ROOT / "config/v3_external_rules.json")
        external["rules"][0]["source"]["review_status"] = "UNVERIFIED"
        with self.assertRaises(ValueError):
            self.publisher_with(external=external).publish_rules()
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["rules"][0]["rationale"] = ""
        with self.assertRaises(ValueError):
            self.publisher_with(policy=policy).publish_rules()

    def test_policy_parameters_are_exported_from_same_limits(self):
        """人工調整的門檻必須同時呈現在對外公式參數，不能上下游不同。"""
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["version"] += "-changed"
        policy["limits"]["max_hedge_ratio"] = "0.85"
        package = self.publisher_with(policy=policy).publish_rules()
        rule = next(r for r in package["internal_rules"] if r["rule_id"] == "INT_HEDGE_CAP")
        self.assertEqual(rule["parameters"]["alpha"], "0.85")

    def test_same_policy_version_cannot_change_definition(self):
        """相同版本換數值會被DB拒絕，必須升版。"""
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["limits"]["max_hedge_ratio"] = "0.85"
        with self.assertRaises(ValueError):
            self.publisher_with(policy=policy).publish_rules()

    def test_source_replacement_is_explicit_and_audited(self):
        """新來源需明確換版與人工聲明，不能藉修改文字悄悄替換來源。"""
        catalog = read_json(ROOT / "config/v3_external_rules.json")
        after = deepcopy(catalog["rules"][0])
        after["source"]["review_status"] = "HUMAN_CONFIRMED"
        with self.assertRaises(ValueError):
            revise_catalog("config/v3_external_rules.json", after["rule_id"], after,
                           "demo-editor", "重新核對原文", "source-v4", self.directory / "blocked.json", self.at)
        result = revise_catalog("config/v3_external_rules.json", after["rule_id"], after,
                                "demo-editor", "重新核對原文", "source-v4", self.directory / "source.json", self.at,
                                allow_source_update=True)
        self.assertEqual(result["rules"][0]["source"]["reviewed_by"], "demo-editor")
        self.assertEqual(len(result["revision_history"]), 1)

    def test_contradictory_policy_is_not_published(self):
        """參數雖各自有效，若與避險上限先天互斥仍不能發布。"""
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        policy["version"] += "-impossible"
        policy["limits"]["max_total_residual_ratio"] = "0.10"
        with self.assertRaises(ValueError):
            self.publisher_with(policy=policy).publish_rules()

    def test_erp_idempotency_key_accepts_native_punctuation(self):
        """交換格式接受ERP原生支援的句點與冒號，不用過窄的案件ID格式。"""
        request = self.request()
        request["erp_context"]["idempotency_key"] = "mas:case.2026-12-12"
        validate("v3_review_request", self.refresh(request))

    def test_original_source_digest_is_checked(self):
        """網址存在不代表原文可信；實際bytes不符就不能發布。"""
        external = read_json(ROOT / "config/v3_external_rules.json")
        source = external["rules"][0]["source"]
        source["snapshot_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.publisher_with(external=external).publish_rules()

    def test_rule_revision_preserves_source_and_reason(self):
        """人工修訂保留原文、修改前後內容及理由，產生新目錄。"""
        catalog = read_json(ROOT / "config/v3_external_rules.json")
        after = deepcopy(catalog["rules"][0])
        after["coverage_limit"] = "人工補充覆核範圍"
        revised = revise_catalog("config/v3_external_rules.json", after["rule_id"], after,
                                 "demo-editor", "補充適用邊界", "reference-v4",
                                 self.directory / "revised.json", self.at)
        self.assertEqual(revised["revision_history"][0]["before"]["source"], after["source"])
        self.assertEqual(revised["revision_history"][0]["reason"], "補充適用邊界")

    def test_paths_outside_risk_are_rejected(self):
        """禁止從Risk功能寫入其他repo，即使參數使用相對路徑。"""
        with self.assertRaises(ValueError):
            risk_path("../mas-e2e-tests/overwrite.json")

    def test_real_delivery_and_cached_integrity(self):
        """真的啟動mas契約測試及Risk讀取器，再驗證重送與檔案篡改不能冒用回執。"""
        self.agent.delivery = TestDelivery(clock=lambda: self.at)
        request = self.request()
        result = self.agent.review_and_dispatch(request)
        receipt = result["delivery"]
        self.assertEqual(result["review"]["decision"], "APPROVE")
        self.assertEqual(receipt["status"], "PASSED", receipt)
        self.assertTrue(receipt["handoff_received"])
        self.assertGreater(receipt["executed"], 0)
        self.assertEqual(receipt["collected"], receipt["executed"] + receipt["skipped"])
        self.assertEqual(self.agent.review_and_dispatch(request), result)
        manifest = read_json(receipt["manifest_path"])
        payload = Path(receipt["manifest_path"]).parent / manifest["payload_file"]
        payload.write_bytes(payload.read_bytes() + b" ")
        corrupted = self.agent.review_and_dispatch(request)
        self.assertEqual(corrupted["delivery"]["status"], "FAILED")

    def test_missing_test_repo_is_delivery_failure(self):
        """不存在的測試環境不會被回報通過，Risk核准與測試狀態分開。"""
        self.agent.delivery = TestDelivery(mas_repo=self.directory / "not-existing", clock=lambda: self.at)
        result = self.agent.review_and_dispatch(self.request())
        self.assertEqual(result["review"]["decision"], "APPROVE")
        self.assertEqual(result["delivery"]["status"], "FAILED")
        self.assertFalse(result["delivery"]["handoff_received"])

    def test_expired_approval_is_not_reused(self):
        """原資料過期後，完全相同請求亦不能重新送測。"""
        request = self.request()
        self.agent.review(request)
        self.at += timedelta(minutes=16)
        result = self.agent.review_and_dispatch(request)
        self.assertEqual(result["review"]["decision"], "REJECT")
        self.assertIsNone(result["delivery"])

    def test_rest_replay_uses_existing_contract(self):
        """驗證真正HTTP轉接器會帶原請求、API key及冪等鍵，並核對完整報表。"""
        context = self.request()["erp_context"]
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(context["report"]).encode()
        with patch("risk_agent.erp_client.build_opener") as factory:
            factory.return_value.open.return_value = response
            verifier = RestERPVerifier("http://127.0.0.1:8000", "SYNTHETIC_TEST_TOKEN")
            proof = verifier.verify(context)
            call = factory.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(call.data), context["request"])
            self.assertEqual(call.get_header("Idempotency-key"), context["idempotency_key"])
            self.assertTrue(proof["request_scope_verified"])

    def test_rest_failure_does_not_fallback(self):
        """網路或認證失敗直接拒絕，不偷偷改用fixture。"""
        context = self.request()["erp_context"]
        with self.assertRaises(ERPVerificationError):
            RestERPVerifier("http://127.0.0.1:8000", "").verify(context)
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"{}"
        with patch("risk_agent.erp_client.build_opener") as factory:
            factory.return_value.open.return_value = response
            with self.assertRaises(ERPVerificationError):
                RestERPVerifier("http://127.0.0.1:8000", "SYNTHETIC_TEST_TOKEN").verify(context)

