"""AI主線設定。只載入Risk自己的.env；連線失敗不切換成固定規則DEMO。"""
from dataclasses import dataclass, field
import os

from .contracts import ROOT
from .v3_utils import risk_path


class AgentUnavailable(ValueError):
    """模型／記憶／工具尚未設定，無法啟動AI主線。"""


@dataclass
class AISettings:
    """預設只要求OpenAI；SQLite免服務，REST／MySQL／MCP均須明確選用。"""
    api_key: str = field(default="", repr=False)
    model: str = ""
    database_url: str = field(default="sqlite:///artifacts/risk/risk.sqlite", repr=False)
    erp_api_url: str = "http://127.0.0.1:8000"
    erp_api_key: str = field(default="", repr=False)
    erp_mcp_url: str = ""
    erp_mcp_token: str = field(default="", repr=False)
    mcp_token: str = field(default="", repr=False)
    mcp_port: int = 8002
    max_turns: int = 16
    timeout_seconds: int = 180
    max_tools: int = 24
    web_search: bool = False
    require_erp_mcp: bool = False
    erp_source: str = "input"
    legal_source_mode: str = "cache"

    @classmethod
    def load(cls):
        """明確讀取Risk/.env，保留現有環境變數，不讀組員的.env或秘密。"""
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env", override=False)
        return cls(
            api_key=os.getenv("OPENAI_API_KEY", ""), model=os.getenv("OPENAI_MODEL", ""),
            database_url=os.getenv("RISK_DATABASE_URL") or "sqlite:///artifacts/risk/risk.sqlite", erp_api_url=os.getenv("ERP_API_URL", "http://127.0.0.1:8000"),
            erp_api_key=os.getenv("ERP_API_KEY", ""), erp_mcp_url=os.getenv("MCP_SERVER_URL", ""),
            erp_mcp_token=os.getenv("MCP_INTERNAL_TOKEN", ""), mcp_token=os.getenv("RISK_MCP_TOKEN", ""),
            mcp_port=int(os.getenv("RISK_MCP_PORT", "8002")),
            max_turns=int(os.getenv("RISK_AGENT_MAX_TURNS", "16")), timeout_seconds=int(os.getenv("RISK_AGENT_TIMEOUT", "180")),
            max_tools=int(os.getenv("RISK_AGENT_MAX_TOOLS", "24")), web_search=os.getenv("RISK_WEB_SEARCH", "false").lower() == "true",
            require_erp_mcp=os.getenv("RISK_REQUIRE_ERP_MCP", "false").lower() == "true",
            erp_source=os.getenv("RISK_ERP_SOURCE", "input"), legal_source_mode=os.getenv("RISK_LEGAL_SOURCE_MODE", "cache"),
        )

    def validate(self, phase, injected_model=False):
        """啟動前核對設定，不把未設定環境當成DEMO，錯誤只列名稱不列值。"""
        missing = []
        if not injected_model:
            missing += [name for name, value in (("OPENAI_API_KEY", self.api_key), ("OPENAI_MODEL", self.model)) if not value]
        if not self.database_url:
            missing.append("RISK_DATABASE_URL")
        source = "mcp" if self.require_erp_mcp else self.erp_source
        if source not in {"input", "rest", "mcp"} or self.legal_source_mode not in {"cache", "live"}:
            raise AgentUnavailable("ERP來源或法規來源模式不支援")
        if phase == "review" and source in {"rest", "mcp"}:
            missing += [name for name, value in (("ERP_API_KEY", self.erp_api_key),) if not value]
            if source == "mcp":
                missing += [name for name, value in (("MCP_SERVER_URL", self.erp_mcp_url), ("MCP_INTERNAL_TOKEN", self.erp_mcp_token)) if not value]
        if missing:
            raise AgentUnavailable("AI主線缺少設定：" + ", ".join(missing))
        if not 1 <= self.max_turns <= 30 or not 1 <= self.max_tools <= 50 or not 1 <= self.timeout_seconds <= 300:
            raise AgentUnavailable("AI步數／工具／時間上限超出支援範圍")

