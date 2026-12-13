"""可重現DEMO：固定合成ERP／匯率，不呼叫求解器或真實交易；送測使用真正pytest。"""
from copy import deepcopy
from decimal import Decimal
from datetime import date, timedelta, timezone
from uuid import uuid4

from .contracts import ROOT, digest, parse_time, read_json, write_json
from .test_delivery import TestDelivery
from .v3_utils import context_hash, risk_path
from .agent_store import AgentStore
from .ai_settings import AISettings
from .offline_runtime import OfflineWorkflow
from .trade_controls import expected_fee


def make_request(package, ratio="0.70", version=1, case_id="ASTER-V3-DEMO", now=None):
    """用既有fixture組成一次完整送審；比例只供展示，不冒充Optimization求解器。"""
    fixture = read_json(ROOT / "examples/v3/erp_fixture.json")
    context = read_json(ROOT / "examples/tw/phase1_input.json")
    market = deepcopy(context["market"])
    market.update(snapshot_id="SIM-TWD-V3-20261212", as_of=fixture["report"]["generated_at"],
                  source={"kind": "SYNTHETIC_DEMO", "reference": "Risk v3 fixed educational FX fixture"})
    inventory = {"as_of": fixture["report"]["generated_at"], "completeness": "CONFIRMED_COMPLETE",
                 "cash_scope": "EXCLUDED", "existing_hedges": [],
                 "source": {"kind": "SYNTHETIC_DEMO", "reference": "Explicitly confirmed empty demo inventory"}}
    legs = []
    for row in fixture["report"]["exposures"]:
        net = Decimal(row["net_exposure"])
        if not net:
            continue
        quote = next(q for q in market["quotes"] if q["currency"] == row["currency"])
        rate = next(q["rate_twd"] for q in quote["forward_rates"] if q["period"] == row["period"])
        for index, bank in enumerate(package["proposal_contract"]["allowed_counterparties"][:2]):
            legs.append({"trade_id": f"NEW-{row['currency']}-{index}",
                         "exposure_key": f"{row['entity_id']}|{row['period']}|{row['currency']}",
                         "product": "deliverable_forward", "currency": row["currency"], "period": row["period"],
                         "direction": "BUY_FOREIGN" if net < 0 else "SELL_FOREIGN",
                         "notional": format(abs(net) * Decimal(ratio) / 2, ".4f"),
                         "forward_rate_twd": rate,
                         "fee_twd": format(expected_fee(package["proposal_contract"]["fee_schedule"], bank, "deliverable_forward"), ".4f"),
                         "counterparty_id": bank})
    request = {"contract_version": "3.0", "case_id": case_id, "policy_bundle_id": package["policy_bundle_id"],
               "policy_hash": package["policy_hash"], "company_profile_hash": package["company_profile_hash"],
               "erp_context": fixture, "market": market, "inventory": inventory,
               "proposal": {"proposal_id": "proposal-v3-demo", "version": version,
                            "solve_status": "FEASIBLE" if legs else "NO_ACTION",
                            "market_snapshot_id": market["snapshot_id"], "legs": legs, "conflict_rule_ids": []},
               "governance_evidence": deepcopy(package["company_profile"]["governance_evidence"]),
               "calculated_metrics": {"note": "demo suggestion, not trusted by Risk"}}
    if now is not None:
        # 只更新明確標示的合成範例，讓AI與離線模式都能用當前時間測同一份資料。
        report = request["erp_context"]["report"]
        old_date = date.fromisoformat(report["as_of_date"])
        current = now.astimezone(timezone(timedelta(hours=8))).date()
        shift = (current.year - old_date.year) * 12 + current.month - old_date.month
        periods = {}
        for row in report["exposures"]:
            old = row["period"]
            year, month = map(int, old.split("-"))
            y, m = divmod(year * 12 + month - 1 + shift, 12)
            periods[old] = f"{y:04d}-{m+1:02d}"
            row["period"] = periods[old]
        stamp = now.isoformat()
        report.update(as_of_date=current.isoformat(), generated_at=stamp, run_id=str(uuid4()))
        report["provenance"].update(source_system="LOCAL_SYNTHETIC_SAMPLE_NOT_LIVE_ERP",
                                    input_hash="sha256:" + digest(report["exposures"]))
        request["erp_context"]["request"]["as_of_date"] = current.isoformat()
        request["erp_context"]["idempotency_key"] = "local-sample-" + uuid4().hex
        request["inventory"]["as_of"] = stamp
        request["market"].update(as_of=stamp, snapshot_id="SIM-" + uuid4().hex)
        request["proposal"]["market_snapshot_id"] = request["market"]["snapshot_id"]
        for quote in request["market"]["quotes"]:
            for rate in quote["forward_rates"]:
                rate["period"] = periods.get(rate["period"], rate["period"])
        for leg in request["proposal"]["legs"]:
            leg["period"] = periods[leg["period"]]
            leg["exposure_key"] = f"{package['scope']['entity_id']}|{leg['period']}|{leg['currency']}"
    request["context_hash"] = context_hash(request)
    return request


def run_demo(mas_repo=None):
    """先拒絕90%方案，再核准70%升版，Risk直接啟動mas契約＋核准交接測試。"""
    directory = risk_path("artifacts/v3_demo/" + uuid4().hex[:12])
    directory.mkdir(parents=True)
    settings = AISettings(database_url="sqlite:///" + (directory / "risk.sqlite").as_posix())
    store = AgentStore(settings.database_url)
    clock = lambda: parse_time(read_json(ROOT / "examples/v3/demo_clock.json")["evaluated_at"])
    try:
        delivery = TestDelivery(mas_repo=mas_repo, clock=clock)
        workflow = OfflineWorkflow(settings, store, clock=clock, delivery=delivery)
        package = workflow.run("publish")["policy_package"]
        case_id = "DEMO-" + uuid4().hex[:12]
        rejected = workflow.run("review", make_request(package, "0.90", 1, case_id))
        approved = workflow.run("review", make_request(package, "0.70", 2, case_id))
        for name, value in (("policy_package", package), ("rejected", rejected), ("approved", approved)):
            write_json(directory / (name + ".json"), value)
        return {"runtime_mode": "OFFLINE", "model_calls": 0, "output_directory": str(directory), "first_decision": rejected["review"]["decision"],
                "second_decision": approved["review"]["decision"], "test_status": approved["delivery"]["status"] if approved["delivery"] else None,
                "review_id": approved["review"]["review_id"], "execution_allowed": False,
                "clock": "FROZEN_SYNTHETIC_DEMO", "optimization": "fixed sample; no solver implementation"}
    finally:
        store.close()

