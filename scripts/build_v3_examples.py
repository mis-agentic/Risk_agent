"""建立明確標示為合成資料的v3交換範例，所有檔案均留在Risk_agent。"""
from copy import deepcopy
import argparse
from datetime import datetime, timezone
from uuid import uuid4
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from risk_agent.contracts import digest, parse_time, read_json, validate, write_json
from risk_agent.policy_publisher import PolicyPublisher
from risk_agent.v3_demo import make_request
from risk_agent.v3_storage import V3Store
from risk_agent.v3_utils import risk_path, write_new_json


def main():
    """補齊ERP原生格式所需provenance，建立固定時鐘、規範包與好／壞送審樣本。"""
    parser = argparse.ArgumentParser(description="Build v3 demo fixtures, or adapt a published policy to a demo review request")
    parser.add_argument("--policy-package")
    parser.add_argument("--output", default="artifacts/manual/review_request.json")
    parser.add_argument("--at", help="Optional shared DEMO assessment clock")
    parser.add_argument("--keep-fixture-time", action="store_true", help="Keep archived fixture timestamps")
    args = parser.parse_args()
    if args.policy_package:
        package = read_json(risk_path(args.policy_package))
        validate("v3_policy_package", package)
        now = None if args.keep_fixture_time else parse_time(args.at) if args.at else datetime.now(timezone.utc)
        write_new_json(args.output, make_request(package, case_id="SAMPLE-" + uuid4().hex[:16], now=now))
        return
    context = read_json(ROOT / "examples/tw/phase1_input.json")
    report = deepcopy(context["erp_report"])
    report.update(as_of_date="2026-12-12", generated_at="2026-12-12T02:00:00Z")
    report["provenance"].update(source_system="PINNED_SYNTHETIC_RISK_V3_NOT_LIVE_ERP",
                                data_version="risk-v3-fixture-1", source_entity_count=1,
                                source_ar_count=24, source_ap_count=24, source_allocation_count=0)
    report["provenance"]["input_hash"] = "sha256:" + digest(report["exposures"])
    validate("v3_erp_report", report)
    fixture = {"request": {"entity_ids": ["TW01"], "as_of_date": report["as_of_date"], "horizon_months": 6,
                           "currencies": None, "include_overdue_summary": True, "scenario": "fixture_only"},
               "idempotency_key": "v3-demo-erp-full", "report": report}
    write_json(ROOT / "examples/v3/erp_fixture.json", fixture)
    clock = "2026-12-12T02:01:00Z"
    write_json(ROOT / "examples/v3/demo_clock.json", {"evaluated_at": clock, "scope": "DEMO_ONLY"})
    store = V3Store(":memory:")
    try:
        package = PolicyPublisher(store, clock=lambda: parse_time(clock)).publish_rules()
        good = make_request(package)
        bad = make_request(package, "0.90")
        for name, value, schema in (("policy_package", package, "v3_policy_package"),
                                    ("review_request", good, "v3_review_request"),
                                    ("review_request_overhedged", bad, "v3_review_request")):
            validate(schema, value)
            write_json(ROOT / ("examples/v3/" + name + ".json"), value)
    finally:
        store.close()


if __name__ == "__main__":
    main()

