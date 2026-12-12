"""v2 可重現案例與交換樣本；所有報價、治理證據及帳務皆為合成資料。"""
from uuid import uuid4

from .contracts import ROOT, parse_time, read_json, write_json
from .storage import Store
from .taiwan_agent import TaiwanRiskAgent
from .tw_checks import amount, money


def make_proposal(context, bundle, hedge_ratio="0.70", version=1):
    """產生分散於兩家模擬銀行的範例提案；只供測試，不取代 Optimization 求解。"""
    legs = []
    for row in bundle["constraints"]["bucket_constraints"]:
        # 此範例輸入沒有既有合約；有既有部位時應由正式求解器扣除，不使用此輔助器。
        if money(row["net_exposure"]) == 0:
            continue
        quote = next(x for x in context["market"]["quotes"] if x["currency"] == row["currency"])
        forward = next(x["rate_twd"] for x in quote["forward_rates"] if x["period"] == row["period"])
        for bank in ("A", "B"):
            legs.append(dict(trade_id=f'{row["exposure_key"]}-{bank}',exposure_key=row["exposure_key"],product="deliverable_forward",
                             currency=row["currency"],period=row["period"],direction=row["required_direction"],
                             notional=amount(abs(money(row["net_exposure"]))*money(hedge_ratio)/2),
                             forward_rate_twd=forward,fee_twd="500.0000",counterparty_id=f"BANK_TW_{bank}_DEMO"))
    return dict(schema_version="2.0",case_id=context["case_id"],constraint_bundle_id=bundle["constraint_bundle_id"],context_hash=bundle["context_hash"],
                export_request=dict(intent="HEDGING_PROPOSAL_FILE",format="JSON"),
                proposal=dict(proposal_id="TW-PROPOSAL-001",version=version,market_snapshot_id=context["market"]["snapshot_id"],legs=legs),
                governance_evidence=read_json(ROOT/"examples/tw/governance_evidence.json"))


def run_demo(write_examples=False):
    """依序示範限制包、無避險退回、70% 配置通過，以及核准 JSON 匯出。

    固定使用2026-12-01時鐘與合成報價，不代表執行當下的市場或最新ERP資料。
    write_examples=False 時把結果寫入 artifacts/tw_demo，每次使用新案件ID；
    True 時使用記憶體資料庫並覆寫 examples/tw，僅供開發者重新生成樣本。
    70%配置由 make_proposal 固定產生，沒有呼叫真正的 Optimization／求解器。
    """
    directory = ROOT/("examples/tw" if write_examples else "artifacts/tw_demo")
    store = Store(":memory:" if write_examples else directory/"risk.sqlite")
    try:
        context = read_json(ROOT/"examples/tw/phase1_input.json")
        if not write_examples:
            context["case_id"] += "-"+uuid4().hex[:8]
        agent = TaiwanRiskAgent(store,read_json(ROOT/"config/tw_policy.json"),clock=lambda:parse_time("2026-12-01T02:01:00Z"))
        bundle = agent.prepare(context)
        bad = make_proposal(context,bundle)
        bad["proposal"]["legs"] = []
        rejected = agent.review(bad)
        good = make_proposal(context,bundle,version=2)
        approved = agent.review(good)
        for name,value in [("phase1_input",context),("phase1_output",bundle),("phase2_rejected_input",bad),("phase2_rejected_output",rejected),("phase2_input",good),("phase2_output",approved)]:
            write_json(directory/f"{name}.json",value)
        export = None
        if not write_examples:
            export = agent.export_file(approved["review_id"],directory/(context["case_id"]+"-approved.json"))
        return dict(phase1=bundle["status"],rejected=rejected["decision"],approved=approved["decision"],metrics=approved["metrics"],export=export)
    finally:
        store.close()
