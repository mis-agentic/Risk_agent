"""匯出AI研究的結構化格式供人工／測試比對，沒有API呼叫或其他repo寫入。"""
from pathlib import Path
import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from risk_agent.agent_types import PolicyResearch
from risk_agent.contracts import write_json


def main():
    """保存可重建JSON Schema；實際執行仍以Pydantic及引用／斷言驗證為準。"""
    schema = PolicyResearch.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "https://risk-agent.local/schemas/agent_research.json"
    write_json(ROOT / "schemas/agent_research.json", schema)


if __name__ == "__main__":
    main()

