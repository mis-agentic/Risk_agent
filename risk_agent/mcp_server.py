"""Risk自己的MCP服務：發布AI研究規範與一次送審；服務token驗證，固定DEMO不在此偷偷替代。"""
from contextlib import asynccontextmanager
from hmac import compare_digest
import json

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Mount

from .ai_runtime import AIWorkflow
from .ai_settings import AISettings, AgentUnavailable
from .contracts import ROOT, read_json


class RiskMCPAuth:
    """僅供內部服務的Bearer token；不是完整OAuth或多租戶授權系統。"""

    def __init__(self, app, token):
        """token由Risk環境設定，不能是空白或範例值。"""
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        """HTTP請求先驗證token；不將token加入工具參數、模型提示或日誌。"""
        if scope["type"] == "http":
            supplied = Headers(scope=scope).get("authorization", "")
            if not compare_digest(supplied.encode(), ("Bearer " + self.token).encode()):
                await JSONResponse({"error": "RISK_MCP_UNAUTHORIZED"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(settings=None, workflow_factory=None):
    """建立loopback MCP ASGI app；啟動時不連MySQL／OpenAI，實際工具呼叫才啟動AI工作。"""
    settings = settings or AISettings.load()
    if not settings.mcp_token or settings.mcp_token == "CHANGE_ME":
        raise AgentUnavailable("啟動Risk MCP前請設定RISK_MCP_TOKEN")
    factory = workflow_factory or (lambda: AIWorkflow(settings))
    server = MCPServer("Corporate-Treasury-Risk", version="0.3.0", subscriptions=False)

    async def run(phase, request=None, session_id="treasury-risk"):
        """統一回報依賴錯誤，不回傳可能含憑證的例外細節。"""
        try:
            return await factory().run(phase, request, session_id)
        except AgentUnavailable as exc:
            return {"runtime_mode": "AI", "status": "UNAVAILABLE", "message": str(exc),
                    "fallback_used": False, "execution_allowed": False}
        except Exception as exc:
            return {"runtime_mode": "AI", "status": "ERROR", "error_type": type(exc).__name__,
                    "fallback_used": False, "execution_allowed": False}

    @server.tool()
    async def publish_risk_policy(session_id: str = "treasury-risk") -> dict:
        """AI自主研究並發布Optimization用規範，不需要先提供ERP資料。"""
        return await run("publish", session_id=session_id)

    @server.tool()
    async def review_hedging_proposal(request_json: str, session_id: str = "treasury-risk") -> dict:
        """一次提供完整v3_review_request；AI排查後由硬檢控制最終輸出送測。"""
        try:
            request = json.loads(request_json)
        except ValueError:
            return {"status": "REJECT", "reason": "INVALID_JSON", "execution_allowed": False}
        return await run("review", request, session_id)

    @server.resource("risk://schemas/review-request", mime_type="application/json")
    def review_schema() -> str:
        """讓其他Agent讀取完整一次送審Schema。"""
        return json.dumps(read_json(ROOT / "schemas/v3_review_request.json"))

    app = server.streamable_http_app(
        json_response=True, stateless_http=True, max_request_body_size=2 * 1024 * 1024,
        transport_security=TransportSecuritySettings(
            allowed_hosts=["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*"],
            allowed_origins=[]))

    @asynccontextmanager
    async def lifespan(host):
        """以SDK管理MCP會話生命週期，不操作其他Agent服務。"""
        async with server.session_manager.run():
            yield

    host = Starlette(routes=[Mount("/", app=app)], lifespan=lifespan)
    host.add_middleware(RiskMCPAuth, token=settings.mcp_token)
    return host

