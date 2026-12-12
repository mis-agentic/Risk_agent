"""真正的OpenAI Agents SDK主線：模型多步選工具、讀原文、查記憶與排查；硬檢仍不可繞過。"""
import asyncio
from copy import deepcopy
import inspect
import json
from functools import wraps
from pathlib import Path
from uuid import uuid4

from agents import Agent, ModelSettings, OpenAIResponsesModel, RunConfig, Runner, WebSearchTool, function_tool
from agents.mcp import MCPServerStreamableHttp
from openai import AsyncOpenAI

from .agent_store import AgentStore
from .agent_types import AgentConclusion, PolicyResearch
from .ai_publisher import AIPolicyPublisher
from .ai_settings import AISettings, AgentUnavailable
from .contracts import ROOT, digest, read_json, validate
from .regulatory_checks import ALLOWED_EVIDENCE
from .research import ResearchLibrary, clean_text, revision_date
from .test_delivery import TestDelivery
from .v3_agent import V3RiskAgent
from .v3_sources import ALLOWED_HOSTS, capture_source
from .v3_utils import stamp, utc_now, write_new_json
from .workflow_services import make_erp_verifier, resolve_publisher, erp_source_mode


class AIWorkflow:
    """同一Risk Agent執行研究發布與方案排查兩階段，保留SQL記憶與工具軌跡。"""

    def __init__(self, settings=None, store=None, model=None, clock=None,
                 erp_verifier=None, delivery=None, source_fetcher=None, mcp_factory=None):
        """測試可明確注入SDK模型／工具替身；正式CLI不能選用假模型或靜默fallback。"""
        self.settings = settings or AISettings.load()
        self.store = store
        self.model = model
        self.clock = clock or utc_now
        self.erp_verifier = erp_verifier
        self.delivery = delivery
        self.source_fetcher = source_fetcher
        self.mcp_factory = mcp_factory

    async def _fetch(self, library, url, run_id):
        """正式擷取在執行緒做網路I/O；SQL記憶仍在主流程更新。"""
        if self.source_fetcher:
            result = self.source_fetcher(url, run_id)
            return await result if inspect.isawaitable(result) else result
        metadata = await asyncio.to_thread(capture_source, "ai-" + run_id[-12:] + "-" + digest(url)[:12],
                                           url, "data/agent_sources", utc_now())
        return library.add_snapshot(metadata)

    async def _erp_mcp(self, request):
        """經SDK Streamable HTTP client取指定ERP報表；API key與token不交給模型。"""
        settings = self.settings
        params = {"url": settings.erp_mcp_url, "headers": {
            "Authorization": "Bearer " + settings.erp_mcp_token, "X-API-Key": settings.erp_api_key},
            "timeout": 10}
        factory = self.mcp_factory or (lambda: MCPServerStreamableHttp(
            name="ERP-Accounting", params=params, client_session_timeout_seconds=10,
            max_retry_attempts=0, max_list_pages=2, use_structured_content=True))
        async with factory() as server:
            reply = await server.call_tool("get_exposure_report", {"run_id": request["erp_context"]["report"]["run_id"]})
        data = getattr(reply, "structured_content", None) or getattr(reply, "structuredContent", None)
        if not data:
            for block in reply.content:
                if getattr(block, "type", None) == "text":
                    try:
                        data = json.loads(block.text)
                        break
                    except (ValueError, AttributeError):
                        continue
        if not isinstance(data, dict) or data.get("error") or data.get("result") != request["erp_context"]["report"]:
            raise ValueError("ERP MCP保存報表不一致或取用失敗")
        return {"run_id": data["result"]["run_id"], "report_hash": digest(data["result"]), "verified": True}

    async def run(self, phase, request=None, session_id="treasury-risk"):
        """真正SDK循環；最後必須引用本輪工具產生的artifact，不能只靠模型文字放行。"""
        if phase not in {"publish", "review"}:
            raise ValueError("未知AI階段")
        self.settings.validate(phase, injected_model=self.model is not None)
        owned_store = self.store is None
        store = self.store or AgentStore(self.settings.database_url)
        try:
            return await self._run(store, phase, request, session_id)
        finally:
            if owned_store:
                store.close()

    async def _run(self, store, phase, request, session_id):
        """建立受控工具集合與狀態；所有具有副作用的結果由控制器保存。"""
        if phase == "review":
            validate("v3_review_request", request)
        run_id = "agent-" + uuid4().hex
        library = ResearchLibrary(store, self.clock)
        library.import_cache()
        context_read, history_read, erp_checked, sources_checked = False, False, False, False
        observed, fresh_ids = {}, set()
        artifact, publisher, engine, tool_count = None, None, None, 0
        package = None
        if phase == "review":
            package = store.package(request["policy_bundle_id"])
            if not package:
                raise ValueError("找不到本地已發布的規範包")
            publisher = resolve_publisher(store, request["policy_bundle_id"], self.clock)
            engine = V3RiskAgent(store, publisher, self.erp_verifier or make_erp_verifier(self.settings, request),
                self.delivery or TestDelivery(clock=self.clock), self.clock)
        store.put_record("run", run_id, {"run_id": run_id, "session_id": session_id, "phase": phase,
                         "status": "RUNNING", "runtime": "SDK_TEST_MODEL" if self.model else "OPENAI_AGENTS_SDK",
                         "model": self.settings.model, "started_at": stamp(self.clock())})

        def record(name, arguments, result):
            """保存工具實際結果與參數hash，任何模型輸出都不能替代這份紀錄。"""
            store.log_event(run_id, name, arguments, result)
            return result

        def tool(function):
            """先檢查預算才執行副作用，並記錄失敗工具；SDK仍可讓模型觀察錯誤後修正。"""
            @wraps(function)
            async def audited(*args, **kwargs):
                """保留原函式signature供SDK產生嚴格schema。"""
                nonlocal tool_count
                tool_count += 1
                if tool_count > self.settings.max_tools:
                    raise ValueError("已達工具呼叫上限")
                result = function(*args, **kwargs)
                return await result if inspect.isawaitable(result) else result

            def on_error(context, error):
                """只回受控錯誤；來源／條件錯誤可修正，連線字串與憑證不送給模型。"""
                message = str(error)[:400] if isinstance(error, ValueError) else "工具連線或執行失敗，請檢查可用性"
                data = {"error": type(error).__name__, "message": message}
                store.log_event(run_id, function.__name__, {"failed": True}, data)
                return json.dumps(data, ensure_ascii=False)

            return function_tool(audited, failure_error_function=on_error)

        @tool
        def get_context() -> str:
            """讀取公司事實、內規、可用證據欄位與本階段任務；第一階段不需要ERP輸入。"""
            nonlocal context_read
            context_read = True
            profile = read_json(ROOT / "config/agent_company_profile.json") if phase == "publish" else package["company_profile"]
            data = {"phase": phase, "company_profile": profile, "available_evidence_fields": sorted(ALLOWED_EVIDENCE),
                    "internal_policy": read_json(ROOT / "config/v3_internal_policy.json"),
                    "erp_source": erp_source_mode(self.settings), "legal_source_mode": self.settings.legal_source_mode,
                    "research_topics": ["DERIVATIVES_GOVERNANCE", "FX_SETTLEMENT", "TAX_ACCOUNTING"]}
            if request:
                data.update(erp_run_id=request["erp_context"]["report"]["run_id"],
                            erp_exposures=request["erp_context"]["report"]["exposures"],
                            proposal=request["proposal"], published_rules=package["external_rules"])
            return json.dumps(record("get_context", {}, data), ensure_ascii=False)

        @tool
        def search_regulations(query: str) -> str:
            """以查詢詞搜尋已擷取的官方原文；這不是固定DEMO規則答案。"""
            return json.dumps(record("search_regulations", {"query": query}, library.search(query)), ensure_ascii=False)

        @tool
        async def fetch_official_source(url: str) -> str:
            """實際擷取官方允許清單URL，取得文件識別；接著read_document才能引用原文。"""
            document = await self._fetch(library, url, run_id)
            fresh_ids.add(document["document_id"])
            data = {k: document[k] for k in ("document_id", "source", "law_revision_date")}
            return json.dumps(record("fetch_official_source", {"url": url}, data), ensure_ascii=False)

        @tool
        def read_document(document_id: str, offset: int = 0) -> str:
            """閱讀指定官方原文段落；引用必須真的出現在本輪工具顯示的文字中。"""
            document = library.read(document_id)
            if not 0 <= offset < len(document["text"]):
                raise ValueError("閱讀位置超出文件")
            text = document["text"][offset:offset + 12000]
            observed.setdefault(document_id, []).append(text)
            data = {**document, "text": text, "offset": offset, "total_characters": len(document["text"])}
            return json.dumps(record("read_document", {"document_id": document_id, "offset": offset}, data), ensure_ascii=False)

        @tool
        def publish_researched_policy(research: PolicyResearch) -> str:
            """引用本輪已讀原文；cache使用本地快照，live另要求本輪擷取。"""
            nonlocal artifact, publisher
            if phase != "publish" or not context_read:
                raise ValueError("請先了解公司與研究範圍")
            if artifact:
                return json.dumps({"artifact_id": artifact["policy_bundle_id"], "status": "ALREADY_PUBLISHED"})
            for rule in research.rules:
                for citation in rule.citations:
                    if self.settings.legal_source_mode == "live" and citation.document_id not in fresh_ids:
                        raise ValueError("請先擷取本輪官方原文，不能只引用舊快取")
                    quote = " ".join(citation.quote.split())
                    if not any(quote in text for text in observed.get(citation.document_id, [])):
                        raise ValueError("引用文字不是本輪已閱讀片段")
            profile = read_json(ROOT / "config/agent_company_profile.json")
            path = library.compile(research, profile["regulatory_facts"], set(observed), run_id, profile.get("research_scope"))
            publisher = AIPolicyPublisher.from_research(store, path, run_id, self.clock)
            artifact = publisher.publish_rules()
            write_new_json("artifacts/agent/" + run_id + "/policy_package.json", artifact)
            return json.dumps(record("publish_researched_policy", {"research_hash": digest(research.model_dump())},
                              {"artifact_id": artifact["policy_bundle_id"], "status": "READY",
                               "rule_ids": [r["rule_id"] for r in artifact["external_rules"]]}), ensure_ascii=False)

        @tool
        def read_case_history() -> str:
            """讀取同案退回歷史與上次工作階段記憶，避免重複提出同一個錯誤方案。"""
            nonlocal history_read
            history_read = True
            history = store.history(request["case_id"]) if request else []
            data = {"session_memory": store.get_record("session", session_id),
                    "reviews": [{"review_id": r["review_id"], "decision": r["decision"],
                                "failed_rules": [c for c in r["checks"] if c["status"] == "FAIL"]} for _, r in history]}
            return json.dumps(record("read_case_history", {}, data), ensure_ascii=False)

        @tool
        async def inspect_erp_report() -> str:
            """預設檢查本案匯入JSON；只有明確設定rest／mcp才會讀取遠端服務。"""
            nonlocal erp_checked
            if phase != "review":
                raise ValueError("發布階段不需ERP資料")
            if erp_source_mode(self.settings) == "mcp":
                data = await self._erp_mcp(request)
            else:
                data = engine.erp_verifier.verify(request["erp_context"])
            erp_checked = True
            return json.dumps(record("inspect_erp_report", {}, data))

        @tool
        async def refresh_policy_evidence() -> str:
            """預設核對本地原文與引用；明確live模式才要求重新擷取網站。"""
            nonlocal sources_checked
            if phase != "review":
                raise ValueError("此工具只供送審排查")
            if self.settings.legal_source_mode == "cache":
                from .v3_sources import verify_snapshot
                count = 0
                for rule in package["external_rules"]:
                    for source in [rule["source"], *rule.get("supporting_sources", [])]:
                        verify_snapshot(source)
                        count += 1
                    for citation in rule.get("citations", []):
                        if citation["quote"] not in library.read(citation["document_id"])["text"]:
                            raise ValueError("本地原文與引用不一致")
                sources_checked = True
                return json.dumps(record("refresh_policy_evidence", {}, {"mode": "LOCAL_CACHE", "source_count": count,
                                           "online_rechecked": False, "source_timestamps_preserved": True}))
            documents = {}
            for rule in package["external_rules"]:
                if not rule.get("citations"):
                    raise ValueError("固定規範未附逐字引用；請先重新研究或明確使用cache模式")
                for citation in rule["citations"]:
                    original = library.read(citation["document_id"])
                    url = original["source"]["source_url"]
                    if url not in documents:
                        documents[url] = await self._fetch(library, url, run_id)
                    current = documents[url]
                    if citation["quote"] not in current["text"] or current["law_revision_date"] != original["law_revision_date"]:
                        raise ValueError("法規引用或來源修正資訊改變，需重新研究發布")
            sources_checked = True
            return json.dumps(record("refresh_policy_evidence", {}, {"unchanged": True, "source_count": len(documents)}))

        @tool
        def run_hard_checks() -> str:
            """執行不可略過的確定性風控；此工具不直接輸出檔案，控制器會再驗後送測。"""
            nonlocal artifact
            if phase != "review" or not context_read or not history_read or not sources_checked:
                raise ValueError("請先讀上下文、記憶及核對法規來源")
            if not erp_checked:
                raise ValueError("尚未檢查本案ERP輸入快照或已選取的服務")
            artifact = engine.review(request)
            return json.dumps(record("run_hard_checks", {}, {"artifact_id": artifact["review_id"],
                              "decision": artifact["decision"], "checks": artifact["checks"], "metrics": artifact["metrics"]}), ensure_ascii=False)

        # 預設只連OpenAI。原文擷取／搜尋必須明確啟用，模型不能自行開啟外部連線。
        tools = [get_context, search_regulations, read_document, read_case_history]
        if self.settings.legal_source_mode == "live":
            tools.append(fetch_official_source)
        if phase == "publish":
            tools.append(publish_researched_policy)
            if self.settings.web_search:
                tools.append(WebSearchTool(filters={"allowed_domains": sorted(ALLOWED_HOSTS)}, search_context_size="medium"))
        else:
            tools.extend([inspect_erp_report, refresh_policy_evidence, run_hard_checks])
        instructions = (ROOT / "risk_agent/ai_instructions.txt").read_text(encoding="utf-8")
        client = AsyncOpenAI(api_key=self.settings.api_key) if self.model is None else None
        model = self.model or OpenAIResponsesModel(model=self.settings.model, openai_client=client)
        agent = Agent(name="Corporate Treasury Risk Agent", instructions=instructions, model=model, tools=tools,
                      output_type=AgentConclusion, model_settings=ModelSettings(parallel_tool_calls=False, store=False))
        goal = "研究並發布有來源、可執行的Optimization規範。" if phase == "publish" else "排查本案方案並呼叫硬性檢查，依真實結果回覆。"
        try:
            result = await asyncio.wait_for(Runner.run(
                agent, goal, max_turns=self.settings.max_turns,
                run_config=RunConfig(tracing_disabled=True, trace_include_sensitive_data=False)),
                timeout=self.settings.timeout_seconds)
            conclusion = AgentConclusion.model_validate(result.final_output)
            expected_id = artifact.get("policy_bundle_id" if phase == "publish" else "review_id") if artifact else None
            if not artifact or conclusion.artifact_id != expected_id or conclusion.status != "COMPLETED":
                output = {"runtime_mode": "AI", "status": "MANUAL_REVIEW", "run_id": run_id,
                          "summary": conclusion.summary, "remaining_gaps": conclusion.remaining_gaps,
                          "reason": "沒有本輪工具產生且被正確引用的完成結果", "execution_allowed": False}
            elif phase == "publish":
                output = {"runtime_mode": "AI", "status": "READY", "run_id": run_id, "summary": conclusion.summary,
                          "policy_package": artifact, "execution_allowed": False}
            else:
                delivered = engine.review_and_dispatch(request)
                output = {"runtime_mode": "AI", "status": delivered["review"]["decision"], "run_id": run_id,
                          "summary": conclusion.summary, **delivered, "execution_allowed": False}
            # hosted web_search本身由SDK執行；另外保留其實際呼叫識別，不能假稱都經過本地function。
            hosted = [getattr(getattr(item, "raw_item", None), "type", None) for item in result.new_items]
            output["tool_trace"] = {"function_calls": tool_count, "hosted_web_search_calls": hosted.count("web_search_call"),
                                    "runner": "SDK_TEST_MODEL" if self.model else "OPENAI_AGENTS_SDK"}
            output["model_calls"] = len(result.raw_responses)
        except Exception as exc:
            output = {"runtime_mode": "AI", "status": "ERROR", "run_id": run_id, "error_type": type(exc).__name__,
                      "summary": "AI模型／工具流程未完成；不發布或送出新核准，請檢查本地設定與工具軌跡。",
                      "fallback_used": False, "execution_allowed": False}
        finally:
            if client:
                await client.close()
        store.put_record("run", run_id, {"run_id": run_id, "phase": phase, "status": output["status"], "result": output})
        store.put_record("session", session_id, {"last_run_id": run_id, "phase": phase, "status": output["status"],
                         "artifact_id": artifact.get("policy_bundle_id" if phase == "publish" else "review_id") if artifact else None})
        write_new_json("artifacts/agent/" + run_id + "/result.json", output)
        return output

