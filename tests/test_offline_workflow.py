"""驗證無OpenAI／MCP／MySQL服務也可完成相同的兩階段與硬檢。"""
from copy import deepcopy
from unittest.mock import patch
import unittest
from uuid import uuid4

from risk_agent.agent_store import AgentStore
from risk_agent.ai_settings import AISettings
from risk_agent.contracts import parse_time, validate
from risk_agent.erp_client import ImportedERPVerifier, ERPVerificationError
from risk_agent.offline_runtime import OfflineWorkflow
from risk_agent.v3_demo import make_request


class OfflineWorkflowTests(unittest.TestCase):
    """本地規範與輸入仍受完整數學、來源及版本檢查。"""

    def setUp(self):
        """不載入.env；使用無任何憑證的獨立記憶體資料庫。"""
        self.store = AgentStore("sqlite:///:memory:")
        self.at = parse_time("2026-12-12T02:01:00Z")
        self.workflow = OfflineWorkflow(AISettings(), self.store, clock=lambda: self.at)

    def tearDown(self):
        """釋放資料庫連線。"""
        self.store.close()

    def test_no_model_sdk_or_network_needed_for_both_phases(self):
        """禁止模型套件與HTTP；90%退回，70%升版可送測且保持零模型呼叫。"""
        with patch.dict("sys.modules", {"agents": None, "openai": None, "mcp": None, "pymysql": None}), \
             patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("禁止外部HTTP")):
            published = self.workflow.run("publish")
            package = published["policy_package"]
            validate("v3_policy_package", package)
            case = "OFFLINE-" + uuid4().hex
            bad = self.workflow.run("review", make_request(package, "0.90", 1, case))
            good = self.workflow.run("review", make_request(package, "0.70", 2, case))
        self.assertEqual(bad["status"], "REJECT")
        self.assertIsNone(bad["delivery"])
        self.assertEqual(good["status"], "APPROVE", good)
        self.assertEqual(good["delivery"]["status"], "PASSED", good["delivery"])
        self.assertTrue(all(result["model_calls"] == 0 for result in (published, bad, good)))
        proof = good["review"]["erp_verification"]
        self.assertEqual(proof["mode"], "LOCAL_INPUT_SNAPSHOT")
        self.assertFalse(proof["request_scope_verified"])
        self.assertFalse(good["execution_allowed"])

    def test_imported_snapshot_cannot_be_changed_after_capture(self):
        """本地資料可用於測試，但AI接觸後不能更換釘選報表。"""
        package = self.workflow.run("publish")["policy_package"]
        context = make_request(package)["erp_context"]
        verifier = ImportedERPVerifier(context)
        changed = deepcopy(context)
        changed["report"]["exposures"][0]["net_exposure"] = "0.0000"
        with self.assertRaises(ERPVerificationError):
            verifier.verify(changed)

    def test_fresh_synthetic_sample_keeps_month_and_source_bindings(self):
        """更新日期仍維持ERP、匯率與合約月份相符，來源明確標示合成。"""
        package = self.workflow.run("publish")["policy_package"]
        now = parse_time("2027-02-01T00:01:00Z")
        request = make_request(package, now=now)
        validate("v3_review_request", request)
        self.assertEqual(request["erp_context"]["report"]["as_of_date"], "2027-02-01")
        self.assertEqual(request["erp_context"]["request"]["as_of_date"], "2027-02-01")
        self.assertIn("SYNTHETIC", request["erp_context"]["report"]["provenance"]["source_system"])
        periods = {row["period"] for row in request["erp_context"]["report"]["exposures"]}
        self.assertTrue(all(leg["period"] in periods and leg["period"] in leg["exposure_key"]
                            for leg in request["proposal"]["legs"]))

    def test_offline_republish_reuses_sources_without_faking_refresh(self):
        """重發規範只換包識別與期限，官方原文擷取時間仍保留。"""
        first = self.workflow.run("publish")["policy_package"]
        result = self.workflow.run("publish", reuse_policy=first["policy_bundle_id"])
        second = result["policy_package"]
        self.assertNotEqual(first["policy_bundle_id"], second["policy_bundle_id"])
        self.assertEqual(first["external_rules"], second["external_rules"])
        self.assertEqual(result["model_calls"], 0)
