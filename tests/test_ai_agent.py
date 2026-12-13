"""AI主線以真正SDK模型介面測工具循環；ScriptedModel是明確測試替身，不呼叫OpenAI。"""
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from uuid import uuid4

try:
    from agents.models.interface import Model, ModelResponse
    from agents.usage import Usage
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
except ImportError:
    raise unittest.SkipTest("需要requirements-agent.txt")

from risk_agent.agent_store import AgentStore
from risk_agent.ai_runtime import AIWorkflow
from risk_agent.ai_settings import AISettings, AgentUnavailable
from risk_agent.contracts import ROOT, read_json, parse_time
from risk_agent.research import ResearchLibrary
from risk_agent.v3_demo import make_request
from risk_agent.erp_client import FixtureERPVerifier
from risk_agent.test_delivery import TestDelivery
from risk_agent.offline_runtime import OfflineWorkflow
from unittest.mock import patch


class ScriptedModel(Model):
    """真正走SDK工具回呼的測試模型，不能被CLI當成正式AI模式。"""

    def __init__(self, steps, forge=False):
        """依序送出function_call；最後引用實際tool output中的artifact。"""
        self.steps = steps
        self.index = 0
        self.forge = forge

    async def get_response(self, *args, **kwargs):
        """產生SDK正式Response物件，讓Runner執行真實的工具解析與回呼。"""
        if self.index < len(self.steps):
            name, arguments = self.steps[self.index]
            self.index += 1
            item = ResponseFunctionToolCall(name=name, arguments=json.dumps(arguments, ensure_ascii=False),
                                             call_id="call-" + str(self.index), type="function_call")
            return ModelResponse(output=[item], usage=Usage(requests=1), response_id="test-" + str(self.index))
        inputs = kwargs.get("input", [])
        reference = None
        for item in reversed(inputs):
            if isinstance(item, dict) and item.get("type") == "function_call_output":
                try:
                    output = json.loads(item["output"])
                    if output.get("artifact_id"):
                        reference = output["artifact_id"]
                        break
                except (ValueError, TypeError, AttributeError):
                    pass
        final = {"status": "COMPLETED", "summary": "SDK_TEST_MODEL：工具循環與結果綁定測試",
                 "artifact_id": "forged-artifact" if self.forge else reference, "remaining_gaps": []}
        output = ResponseOutputMessage(id="test-final", role="assistant", status="completed", type="message",
                 content=[ResponseOutputText(type="output_text", text=json.dumps(final, ensure_ascii=False), annotations=[])])
        return ModelResponse(output=[output], usage=Usage(requests=1), response_id="test-final")

    async def stream_response(self, *args, **kwargs):
        """本測試不使用streaming。"""
        if False:
            yield None


class FakeMCP:
    """明確模擬ERP MCP回應，供SDK client工具整合測試。"""

    def __init__(self, report):
        """保存應返回的完整原生ERP報表。"""
        self.report = report

    async def __aenter__(self):
        """模擬MCP會話開啟。"""
        return self

    async def __aexit__(self, *args):
        """模擬MCP會話清理。"""
        return None

    async def call_tool(self, name, arguments):
        """只能讀本案report，未提供SQL或任意工具。"""
        assert name == "get_exposure_report"
        assert arguments["run_id"] == self.report["run_id"]
        return SimpleNamespace(structured_content={"result": self.report, "error": None}, content=[])


class AIWorkflowTests(unittest.IsolatedAsyncioTestCase):
    """使用SQLAlchemy記憶體DB與固定真實原文快照，檢查AI層不能繞過工具。"""

    def setUp(self):
        """建立獨立Agent記憶與原文庫，不修改DEMO外規或組員repo。"""
        self.store = AgentStore("sqlite:///:memory:")
        self.at = parse_time("2026-12-12T02:01:00Z")
        self.settings = AISettings(model="SDK_TEST_MODEL", database_url="sqlite:///:memory:",
                                   erp_api_key="TEST_ONLY", erp_mcp_url="http://127.0.0.1:8001/mcp",
                                   erp_mcp_token="TEST_ONLY", web_search=False, require_erp_mcp=True, legal_source_mode="live")
        self.library = ResearchLibrary(self.store, lambda: self.at)
        captures = read_json(ROOT / "data/regulatory_sources/catalog_capture.json")
        self.documents = {key: self.library.add_snapshot(value) for key, value in captures.items()}
        self.by_url = {d["source"]["source_url"]: d for d in self.documents.values()}

    def tearDown(self):
        """釋放本案SQL連線。"""
        self.store.close()

    def fetch(self, url, run_id):
        """明確的測試擷取替身，返回已保存實際官方原文，不發網路請求。"""
        if url not in self.by_url:
            raise ValueError("測試沒有該來源")
        return self.by_url[url]

    def research(self):
        """構造有實際原文引用的SDK測試資料；不宣稱是LLM或法律研究品質驗證。"""
        docs = self.documents
        conditions = [{"field": "jurisdiction", "equals": "TW"},
                      {"field": "is_public_company", "equals": "true"},
                      {"field": "is_financial_institution", "equals": "false"},
                      {"field": "purpose", "equals": "BUSINESS_HEDGING"}]
        def citation(key):
            """取真正存在的原文片段供引用綁定測試。"""
            doc = docs[key]
            start = doc["text"].find("公開發行公司從事衍生性商品交易")
            start = max(start, 0)
            return {"document_id": doc["document_id"], "quote": doc["text"][start:start+600]}

        return {"topics": [
            {"topic": "DERIVATIVES_GOVERNANCE", "disposition": "COVERED", "reason": "測試治理檢查", "document_ids": [docs["fsc_20"]["document_id"]]},
            {"topic": "FX_SETTLEMENT", "disposition": "DEFERRED", "reason": "本測試僅提案，不判斷實際結匯", "document_ids": [docs["cbc_order"]["document_id"]]},
            {"topic": "TAX_ACCOUNTING", "disposition": "DEFERRED", "reason": "本測試未查稅額，保留未涵蓋範圍", "document_ids": [docs["fsc_19"]["document_id"]]},
        ], "rules": [
            {"rule_id": "AI_TEST_GOVERNANCE", "title": "公開發行公司取得或處分資產處理準則", "article": "20",
             "disposition": "APPLIES", "conditions": conditions, "reason": "SDK測試：角色分離與評估安排",
             "citations": [citation("fsc_20")], "assertions": [
                 {"kind": "DISTINCT_ROLES", "fields": [], "threshold": None, "explanation": "三種作業人員不同"},
                 {"kind": "RISK_INDEPENDENCE", "fields": [], "threshold": None, "explanation": "風控獨立"},
                 {"kind": "MIN_HEDGING_REVIEWS", "fields": [], "threshold": 2, "explanation": "每月至少兩次安排"}],
             "required_evidence": ["personnel", "valuation_schedule_ref", "hedging_reviews_per_month"],
             "limitations": "SDK工具與引用測試，不驗證實際法遵"},
            {"rule_id": "AI_TEST_LIMITS", "title": "公開發行公司取得或處分資產處理準則", "article": "19",
             "disposition": "APPLIES", "conditions": conditions, "reason": "SDK測試：程序與額度",
             "citations": [citation("fsc_19")],
             "assertions": [{"kind": "LIMITS_DEFINED", "fields": [], "threshold": None, "explanation": "額度存在"}],
             "required_evidence": ["policy_approval_ref", "procedure_ref"], "limitations": "模擬設定"},
            {"rule_id": "AI_TEST_SETTLEMENT", "title": "央行年度額度說明", "article": "公告",
             "disposition": "DEFERRED", "conditions": conditions, "reason": "實際結匯另查",
             "citations": [citation("cbc_order")], "assertions": [], "required_evidence": [], "limitations": "未判定真實結匯"}
        ], "unresolved_questions": []}

    def publishing_steps(self, research=None, omit_reads=False):
        """建立SDK選工具序列，讓是否閱讀原文成為實際可驗證差異。"""
        steps = [("get_context", {})]
        for key in ("fsc_19", "fsc_20", "cbc_order"):
            doc = self.documents[key]
            steps.append(("fetch_official_source", {"url": doc["source"]["source_url"]}))
            if not omit_reads:
                steps.append(("read_document", {"document_id": doc["document_id"], "offset": 0}))
        steps.append(("publish_researched_policy", {"research": research or self.research()}))
        return steps

    async def publish(self):
        """執行真正Runner循環，回傳由工具產生的規範包。"""
        model = ScriptedModel(self.publishing_steps())
        workflow = AIWorkflow(self.settings, self.store, model, lambda: self.at, source_fetcher=self.fetch)
        return await workflow.run("publish", session_id="test-publish")

    async def test_sdk_loop_publishes_cited_dynamic_rules(self):
        """驗證不是固定四組外規，且每個發布結果都來自真實SDK function_call。"""
        result = await self.publish()
        self.assertEqual(result["status"], "READY", result)
        package = result["policy_package"]
        self.assertEqual(len(package["external_rules"]), 3)
        self.assertTrue(all(rule["origin"] == "AI_RESEARCH" for rule in package["external_rules"]))
        self.assertEqual(result["tool_trace"]["runner"], "SDK_TEST_MODEL")
        self.assertEqual(result["tool_trace"]["function_calls"], 8)
        self.assertTrue(self.store.events_for(result["run_id"]))

    async def test_fake_model_approval_without_tools_is_not_published(self):
        """LLM只說完成或自造識別不能產生READY。"""
        workflow = AIWorkflow(self.settings, self.store, ScriptedModel([], forge=True), lambda: self.at)
        result = await workflow.run("publish")
        self.assertEqual(result["status"], "MANUAL_REVIEW")

    async def test_unread_source_cannot_be_cited(self):
        """有擷取但沒讀到原文也不能發布。"""
        workflow = AIWorkflow(self.settings, self.store, ScriptedModel(self.publishing_steps(omit_reads=True)),
                              lambda: self.at, source_fetcher=self.fetch)
        result = await workflow.run("publish")
        self.assertNotEqual(result["status"], "READY")
        self.assertTrue(any(e["tool"] == "publish_researched_policy" for e in self.store.events_for(result["run_id"])))

    async def test_hallucinated_quote_and_unsupported_check_block_publish(self):
        """引用不存在或要求尚未支援的檢查，不可用模型自信程度放行。"""
        for kind in ("quote", "unsupported"):
            research = self.research()
            if kind == "quote":
                research["rules"][0]["citations"][0]["quote"] = "這段法規文字實際不存在，禁止假引用"
            else:
                research["rules"][0]["assertions"][0]["kind"] = "UNSUPPORTED"
            workflow = AIWorkflow(self.settings, self.store, ScriptedModel(self.publishing_steps(research)),
                                  lambda: self.at, source_fetcher=self.fetch)
            result = await workflow.run("publish")
            self.assertNotEqual(result["status"], "READY")

    async def test_sdk_review_uses_memory_mcp_and_hard_gate(self):
        """AI讀記憶／原文／MCP後交硬檢，控制器真正輸出送測，模型沒有核准捷徑。"""
        published = await self.publish()
        self.assertEqual(published["status"], "READY", published)
        request = make_request(published["policy_package"], case_id="AI-" + uuid4().hex)
        steps = [("get_context", {}), ("read_case_history", {}), ("refresh_policy_evidence", {}),
                 ("inspect_erp_report", {}), ("run_hard_checks", {})]
        workflow = AIWorkflow(self.settings, self.store, ScriptedModel(steps), lambda: self.at,
                   erp_verifier=FixtureERPVerifier(), delivery=TestDelivery(clock=lambda: self.at),
                   source_fetcher=self.fetch, mcp_factory=lambda: FakeMCP(request["erp_context"]["report"]))
        result = await workflow.run("review", request, session_id="test-review")
        self.assertEqual(result["status"], "APPROVE", result)
        self.assertEqual(result["delivery"]["status"], "PASSED", result["delivery"])
        self.assertFalse(result["execution_allowed"])
        names = {e["tool"] for e in self.store.events_for(result["run_id"])}
        self.assertTrue({"read_case_history", "inspect_erp_report", "run_hard_checks"} <= names)

    async def test_ai_cannot_approve_overhedged_proposal(self):
        """模型可完成排查，但90%方案仍由控制器硬性退回，沒有送測產物。"""
        published = await self.publish()
        request = make_request(published["policy_package"], "0.90", case_id="AI-" + uuid4().hex)
        steps = [("get_context", {}), ("read_case_history", {}), ("refresh_policy_evidence", {}),
                 ("inspect_erp_report", {}), ("run_hard_checks", {})]
        workflow = AIWorkflow(self.settings, self.store, ScriptedModel(steps), lambda: self.at,
                   erp_verifier=FixtureERPVerifier(), source_fetcher=self.fetch,
                   mcp_factory=lambda: FakeMCP(request["erp_context"]["report"]))
        result = await workflow.run("review", request)
        self.assertEqual(result["status"], "REJECT", result)
        self.assertIsNone(result["delivery"])
        self.assertFalse((ROOT / "artifacts/outbox" / request["case_id"]).exists())

    def test_ai_mode_needs_configuration_without_demo_fallback(self):
        """正式AI模式沒有key時就失敗，不拿固定條件冒充AI。"""
        with self.assertRaises(AgentUnavailable):
            AISettings().validate("publish")

    def test_memory_never_accepts_erp_database(self):
        """Risk只能使用獨立資料庫，不直接寫組員ERP資料庫。"""
        with self.assertRaises(ValueError):
            AgentStore("mysql+pymysql://unused:unused@127.0.0.1/erp_demo")

    def test_default_settings_only_require_openai(self):
        """兩階段預設只需模型key與名稱，不要求資料庫服務或ERP／MCP憑證。"""
        settings = AISettings(api_key="SYNTHETIC_CONFIG_TEST", model="TEST_ONLY")
        settings.validate("publish")
        settings.validate("review")
        self.assertTrue(settings.database_url.startswith("sqlite:///"))
        self.assertEqual(settings.erp_source, "input")
        self.assertEqual(settings.legal_source_mode, "cache")
        self.assertFalse(settings.require_erp_mcp)
        self.assertFalse(settings.web_search)

    async def test_default_ai_uses_local_text_then_offline_can_review_and_reuse(self):
        """AI研究只讀本地原文；同一AI包能零token送審與重發，不依賴服務。"""
        settings = AISettings(model="SDK_TEST_MODEL", database_url="sqlite:///:memory:")
        research = self.research()
        # 後續交易／稅務範圍可明確延後，不以無關法規充當已完成判斷。
        for topic in research["topics"][1:]:
            topic["document_ids"] = []
        steps = [(name, args) for name, args in self.publishing_steps(research)
                 if name != "fetch_official_source"]
        workflow = AIWorkflow(settings, self.store, ScriptedModel(steps), lambda: self.at)
        with patch("risk_agent.ai_runtime.capture_source", side_effect=AssertionError("禁止抓網頁")):
            published = await workflow.run("publish")
        self.assertEqual(published["status"], "READY", published)
        names = {e["tool"] for e in self.store.events_for(published["run_id"])}
        self.assertNotIn("fetch_official_source", names)
        offline = OfflineWorkflow(settings, self.store, clock=lambda: self.at)
        with patch("risk_agent.ai_runtime.AsyncOpenAI", side_effect=AssertionError("禁止模型client")):
            reused = offline.run("publish", reuse_policy=published["policy_package"]["policy_bundle_id"])
            reviewed = offline.run("review", make_request(reused["policy_package"], case_id="REUSE-" + uuid4().hex))
        self.assertEqual(reused["model_calls"], 0)
        self.assertEqual(reviewed["model_calls"], 0)
        self.assertEqual(reviewed["status"], "APPROVE", reviewed)
        self.assertEqual(reviewed["delivery"]["status"], "PASSED")
        self.assertEqual(reused["policy_package"]["external_rules"], published["policy_package"]["external_rules"])

    async def test_ai_and_offline_review_same_policy_with_identical_metrics(self):
        """只切換AI排查層；ERP快照、法規包、數值工具與送測閘門保持相同。"""
        settings = AISettings(model="SDK_TEST_MODEL", database_url="sqlite:///:memory:")
        offline = OfflineWorkflow(settings, self.store, clock=lambda: self.at)
        package = offline.run("publish")["policy_package"]
        local = offline.run("review", make_request(package, case_id="LOCAL-" + uuid4().hex))
        steps = [("get_context", {}), ("read_case_history", {}), ("refresh_policy_evidence", {}),
                 ("inspect_erp_report", {}), ("run_hard_checks", {})]
        workflow = AIWorkflow(settings, self.store, ScriptedModel(steps), lambda: self.at)
        with patch("risk_agent.ai_runtime.AIWorkflow._erp_mcp", side_effect=AssertionError("禁止MCP")), \
             patch("risk_agent.erp_client.RestERPVerifier.verify", side_effect=AssertionError("禁止ERP服務")), \
             patch("risk_agent.ai_runtime.capture_source", side_effect=AssertionError("禁止抓網頁")):
            result = await workflow.run("review", make_request(package, case_id="AI-LOCAL-" + uuid4().hex))
        self.assertEqual(result["status"], local["status"], result)
        self.assertEqual(result["review"]["metrics"], local["review"]["metrics"])
        self.assertEqual(result["delivery"]["status"], "PASSED")
        self.assertFalse(result["review"]["erp_verification"]["request_scope_verified"])

    async def test_ai_cannot_approve_zero_fee_or_same_bank_split(self):
        """AI即使回COMPLETED，費用假報及拆單超限仍由共同硬檢退回且不得送測。"""
        from copy import deepcopy
        settings = AISettings(model="SDK_TEST_MODEL", database_url="sqlite:///:memory:")
        package = OfflineWorkflow(settings, self.store, clock=lambda: self.at).run("publish")["policy_package"]
        for attack, code in (("fee", "FEE_VERIFICATION"), ("split", "INT_CONTRACT_NOTIONAL")):
            with self.subTest(attack=attack):
                request = make_request(package, case_id="AI-ATTACK-" + uuid4().hex)
                if attack == "fee":
                    request["proposal"]["legs"][0]["fee_twd"] = "0.0000"
                else:
                    first, second = request["proposal"]["legs"][:2]
                    first["notional"], second["notional"] = "100000.0000", "80000.0000"
                    split = deepcopy(first)
                    split["trade_id"] = "AI-SPLIT"
                    request["proposal"]["legs"].append(split)
                    request["proposal"]["legs"][2]["notional"] = "50000.0000"
                    request["proposal"]["legs"][3]["notional"] = "90000.0000"
                steps = [("get_context", {}), ("read_case_history", {}), ("refresh_policy_evidence", {}),
                         ("inspect_erp_report", {}), ("run_hard_checks", {})]
                result = await AIWorkflow(settings, self.store, ScriptedModel(steps), lambda: self.at).run("review", request)
                self.assertEqual(result["status"], "REJECT", result)
                self.assertIn(code, {c["rule_id"] for c in result["review"]["checks"] if c["status"] == "FAIL"})
                self.assertIsNone(result["delivery"])
                self.assertFalse((ROOT / "artifacts/outbox" / request["case_id"]).exists())



class MCPProtocolTests(unittest.IsolatedAsyncioTestCase):
    """驗證真的MCP協定封包及token，沒有啟動外部服務或呼叫OpenAI。"""

    async def test_mcp_auth_tools_and_publish_contract(self):
        """以ASGI走initialize／tools/list／tools/call，不用假裝普通JSON就是MCP。"""
        import httpx
        from mcp.types import LATEST_PROTOCOL_VERSION
        from risk_agent.mcp_server import create_app

        class ProtocolWorkflow:
            """只替代AI工作本體，MCP協定與認證由真實SDK執行。"""
            async def run(self, phase, request=None, session_id="test"):
                """回傳明確標記的協定測試資料。"""
                return {"runtime_mode": "AI", "status": "READY", "phase": phase, "protocol_test_double": True}

        settings = AISettings(mcp_token="SYNTHETIC_MCP_TEST_ONLY")
        app = create_app(settings, workflow_factory=ProtocolWorkflow)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                denied = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 0, "method": "tools/list"})
                self.assertEqual(denied.status_code, 401)
                client.headers.update({"Authorization": "Bearer SYNTHETIC_MCP_TEST_ONLY",
                                       "Accept": "application/json, text/event-stream"})
                init = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": LATEST_PROTOCOL_VERSION, "capabilities": {},
                               "clientInfo": {"name": "risk-protocol-test", "version": "1"}}})
                self.assertEqual(init.status_code, 200, init.text)
                client.headers["MCP-Protocol-Version"] = LATEST_PROTOCOL_VERSION
                envelope = {"io.modelcontextprotocol/protocolVersion": LATEST_PROTOCOL_VERSION,
                            "io.modelcontextprotocol/clientCapabilities": {}}
                listed = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list",
                    "params": {"_meta": envelope}}, headers={"mcp-method": "tools/list"})
                self.assertEqual(listed.status_code, 200, listed.text)
                names = {tool["name"] for tool in listed.json()["result"]["tools"]}
                self.assertEqual(names, {"publish_risk_policy", "review_hedging_proposal"})
                called = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                    "params": {"name": "publish_risk_policy", "arguments": {"session_id": "test"}, "_meta": envelope}},
                    headers={"mcp-method": "tools/call", "mcp-name": "publish_risk_policy"})
                self.assertEqual(called.status_code, 200, called.text)
                result = called.json()["result"]
                data = result.get("structuredContent") or json.loads(result["content"][0]["text"])
                self.assertEqual(data["phase"], "publish")

    def test_mcp_never_starts_with_blank_token(self):
        """沒有Risk服務token時不能提供匿名的AI操作入口。"""
        from risk_agent.mcp_server import create_app
        with self.assertRaises(AgentUnavailable):
            create_app(AISettings())
