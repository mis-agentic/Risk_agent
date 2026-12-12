"""由Risk啟動、在mas-e2e-tests工作目錄收集的交接測試；不修改測試repo。"""
import os
import pytest

from risk_agent.handoff_reader import read_verified_handoff
from risk_agent.v3_utils import write_new_json

pytestmark = pytest.mark.e2e


def test_risk_approved_output_is_received_and_recomputed():
    """真正讀取本次核准內容、重算風控，最後才建立接收證據。"""
    path = os.environ.get("RISK_APPROVED_MANIFEST")
    if not path:
        pytest.skip("只由Risk送測轉接器明確啟動")
    manifest, payload = read_verified_handoff(path, os.environ["RISK_EVALUATED_AT"])
    assert payload["execution_allowed"] is False
    assert payload["scope"] == "DEMO_PROPOSAL_TEST_ONLY"
    write_new_json(os.environ["RISK_HANDOFF_ACK"], {
        "review_id": manifest["review_id"], "approved_payload_sha256": manifest["approved_payload_sha256"],
        "source_run_id": payload["source_run_id"], "received_and_recomputed": True,
    })

