"""v3 硬性檢查；只依已發布規則和原始上下文重算，不採信求解器的合規聲明。"""
from collections import defaultdict
from decimal import Decimal, localcontext
from itertools import product

from .contracts import parse_time
from .tw_checks import (amount, check_legs, context_checks, governance_checks, money,
                        positions_from_erp, quote_map)
from .v3_utils import context_hash
from .regulatory_checks import evaluate_assertions
from .trade_controls import expected_fee, validate_fee_schedule, validate_notional_rule

ZERO = Decimal("0")


def check(rule_id, ok, message, package=None, field=None, actual=None, limit=None,
          difference=None, category="RULE_VIOLATION", action="REOPTIMIZE"):
    """產生完整PASS／FAIL紀錄；附外規原始來源或內規理由供上下游和人工對照。"""
    external = next((r for r in (package or {}).get("external_rules", []) if r["rule_id"] == rule_id), None)
    internal = next((r for r in (package or {}).get("internal_rules", []) if r["rule_id"] == rule_id), None)
    return {
        "rule_id": rule_id, "status": "PASS" if ok else "FAIL", "category": category,
        "message": message, "field": field, "actual": actual, "limit": limit, "difference": difference,
        "required_action": "NONE" if ok else action,
        "sources": [] if not external else [external["source"], *external.get("supporting_sources", [])],
        "rationale": internal["rationale"] if internal else None,
    }


def failed(checks):
    """檢查紀錄中任一FAIL即阻擋；PASS不抵銷其他失敗。"""
    return any(item["status"] == "FAIL" for item in checks)


def fee_checks(request, package, evaluated_at):
    """逐筆對照Risk發布的費率；低報、高報及既有庫存錯報都不參與後續風險計算。"""
    schedule = package["proposal_contract"].get("fee_schedule")
    try:
        validate_fee_schedule(schedule, package["proposal_contract"]["allowed_counterparties"],
                              parse_time(evaluated_at))
    except ValueError as exc:
        return [check("FEE_SCHEDULE", False, str(exc), package,
                      category="MISSING_DATA", action="MANUAL_REVIEW")]
    checks = []
    for label, legs in (("inventory.existing_hedges", request["inventory"]["existing_hedges"]),
                        ("proposal.legs", request["proposal"]["legs"])):
        for leg in legs:
            try:
                expected = expected_fee(schedule, leg["counterparty_id"], leg["product"])
            except ValueError as exc:
                checks.append(check("FEE_SCHEDULE", False, str(exc), package,
                                    field=leg["trade_id"], category="MISSING_DATA", action="MANUAL_REVIEW"))
                continue
            actual = money(leg["fee_twd"])
            item = check("FEE_VERIFICATION", actual == expected,
                         "合約費用須等於Risk發布的每筆模擬費率", package,
                         field=f"{label}[{leg['trade_id']}].fee_twd", actual=amount(actual),
                         limit=amount(expected), difference=amount(actual - expected),
                         category="FEE_MISMATCH", action="REBUILD_CONTEXT" if label.startswith("inventory") else "REOPTIMIZE")
            item["sources"] = [{"schedule_id": schedule["schedule_id"], **schedule["source"]}]
            item["rationale"] = schedule["source"]["rationale"]
            checks.append(item)
    return checks


def bridge_context(request, package):
    """重用v2已驗證的月份／方向工具，但資料來源與門檻均來自本次v3包。"""
    return {"mode": "DEMO", "entity": package["company_profile"],
            "erp_report": request["erp_context"]["report"], "market": request["market"],
            "inventory": request["inventory"]}


def bridge_policy(package):
    """只對接既有工具所需欄位，不把舊v2的90%或固定幣別限額帶進v3。"""
    return {**package["limits"], "approved_counterparties": package["proposal_contract"]["allowed_counterparties"],
            "max_erp_age_days": package["freshness"]["erp_as_of_max_calendar_days"],
            "max_market_age_seconds": package["freshness"]["market_max_age_seconds"],
            "max_context_age_seconds": package["freshness"]["erp_generated_max_age_seconds"],
            # 政策期限已由publisher做含時區的精確檢查；不再用v2字串曆日重判，避免時區跨日誤拒。
            "effective_from": "1900-01-01", "effective_to": "9999-12-31"}


def validate_context(request, package, evaluated_at):
    """檢查完整報表、資料時效、全部月份報價、庫存及治理；錯誤時不計風險數字。"""
    context, old_policy = bridge_context(request, package), bridge_policy(package)
    checks = []
    try:
        validate_notional_rule(package["internal_rules"])
    except ValueError as exc:
        checks.append(check("NOTIONAL_POLICY", False, str(exc), package,
                            category="POLICY_INVALID", action="MANUAL_REVIEW"))
    checks.extend(fee_checks(request, package, evaluated_at))
    for item in context_checks(context, old_policy, evaluated_at):
        if item["code"] == "INVENTORY_TIME":
            continue
        checks.append(check(item["code"], False, item["message"], package, actual=item["actual"], limit=item["limit"],
                            category="STALE_DATA" if "TIME" in item["code"] or "DATE" in item["code"] or "GENERATED" in item["code"] else "MISSING_DATA",
                            action="REBUILD_CONTEXT"))
    inventory_age = (parse_time(evaluated_at) - parse_time(request["inventory"]["as_of"])).total_seconds()
    checks.append(check("INVENTORY_TIME", 0 <= inventory_age <= package["freshness"]["inventory_max_age_seconds"],
                        "庫存須在自己的時效內且不可在未來", package, category="STALE_DATA", action="REBUILD_CONTEXT"))
    report = request["erp_context"]["report"]
    erp_request = request["erp_context"]["request"]
    expected = {**package["erp_request_template"], "as_of_date": erp_request["as_of_date"], "scenario": erp_request["scenario"]}
    checks.append(check("ERP_SCOPE", erp_request == expected and report["as_of_date"] == erp_request["as_of_date"]
                        and report["horizon_months"] == erp_request["horizon_months"],
                        "核對完整法人／六個月／未篩選幣別的查詢範圍", package,
                        category="OUT_OF_SCOPE", action="REBUILD_CONTEXT"))
    checks.append(check("CONTEXT_HASH", request["context_hash"] == context_hash(request),
                        "計算依據雜湊必須一致", package, category="MISSING_DATA", action="REBUILD_CONTEXT"))
    checks.append(check("MARKET_BINDING", request["proposal"]["market_snapshot_id"] == request["market"]["snapshot_id"],
                        "提案須使用同一市場快照", package, category="MISSING_DATA", action="REBUILD_CONTEXT"))
    # profile由Risk發布與保存，不能讓Opt自行改角色或刪掉內控參照後宣稱合法。
    evidence = request["governance_evidence"]
    checks.append(check("GOVERNANCE_BINDING", evidence == package["company_profile"]["governance_evidence"],
                        "治理證據須匹配Risk發布的公司設定", package, category="MISSING_DATA", action="MANUAL_REVIEW"))
    governance_issues = governance_checks(evidence, package["scope"]["is_public_company"])
    if any(rule.get("origin") == "AI_RESEARCH" for rule in package["external_rules"]):
        # 專案內控底線仍強制執行；AI選取法規不能放寬已設定的人員分離及評估安排。
        for item in governance_issues:
            checks.append(check("COMPANY_GOVERNANCE_FLOOR", False, item["message"], package,
                                category="MISSING_DATA", action="MANUAL_REVIEW"))
    for rule in package["external_rules"]:
        stage = rule["enforcement_stage"]
        if stage == "DEFERRED_TO_EXECUTION":
            # 方案送測沒有實際結匯資料；保留義務與來源，但不能把未檢查寫成PASS。
            deferred = check(rule["rule_id"], True, rule["requirement_summary"], package,
                             category="DEFERRED_TO_EXECUTION")
            deferred["status"] = "DEFERRED"
            deferred["required_action"] = "REVIEW_AT_EXECUTION_STAGE"
            checks.append(deferred)
            continue
        if stage != "PRE_TEST_PROPOSAL":
            checks.append(check(rule["rule_id"], False, "尚未支援這個外規檢查階段", package,
                                category="OUT_OF_SCOPE", action="MANUAL_REVIEW"))
            continue
        ok = all(evidence.get(key) is not None for key in rule["required_evidence"])
        if rule.get("origin") == "AI_RESEARCH":
            try:
                ok = ok and evaluate_assertions(rule, evidence, package["limits"], package["company_profile"]["regulatory_facts"])
            except ValueError:
                ok = False
        elif rule["rule_id"] == "TW_FSC_20_ROLE_AND_REVIEW":
            ok = ok and not governance_issues
        checks.append(check(rule["rule_id"], ok, rule["requirement_summary"], package,
                            category="MISSING_DATA", action="MANUAL_REVIEW"))
    try:
        positions, quotes = positions_from_erp(context), quote_map(context)
        for position in positions:
            currency, period = position["currency"], position["period"]
            if currency not in package["scope"]["currencies"]:
                raise ValueError("ERP包含尚未支援幣別，禁止刪除後縮小分母")
            if currency not in quotes:
                raise ValueError("缺少曝險幣別即期匯率")
            rates = quotes[currency]["forward_rates"]
            if len({r["period"] for r in rates}) != len(rates) or period not in {r["period"] for r in rates}:
                raise ValueError("遠期報價月份重複或不完整")
        old, new = request["inventory"]["existing_hedges"], request["proposal"]["legs"]
        for existing, legs in ((True, old), (False, new)):
            for item in check_legs(legs, positions, quotes, old_policy, existing):
                checks.append(check(item["code"], False, item["message"], package,
                                    category="OUT_OF_SCOPE" if item["code"] == "LEG_SCOPE" else "RULE_VIOLATION"))
        checks.append(check("TRADE_IDS", len({x["trade_id"] for x in old + new}) == len(old + new),
                            "既有及新增合約ID不可重複", package))
    except (ValueError, KeyError) as exc:
        checks.append(check("INPUT_SEMANTICS", False, str(exc), package, category="MISSING_DATA", action="REBUILD_CONTEXT"))
        return checks, [], {}
    return checks, positions, quotes


def numeric_checks(positions, quotes, legs, package):
    """以高精度Decimal重算名目額、動態限額與最多8組共同壓力情境。"""
    with localcontext() as ctx:
        # 金額與價格有Schema上限；高精度足以容納D0*R及D_c平方，不靠float容差放行。
        ctx.prec = 128
        return _numeric_checks(positions, quotes, legs, package)


def _numeric_checks(positions, quotes, legs, package):
    """執行純計算，回傳完整逐條檢查及可追溯metrics；不修改案件或寫檔。"""
    limits = {k: money(v) for k, v in package["limits"].items() if k != "spot_shocks"}
    currency_base, residual, hedge, bank, position_bank = (defaultdict(lambda: ZERO) for _ in range(5))
    for row in positions:
        currency_base[row["currency"]] += abs(money(row["net_exposure"])) * money(quotes[row["currency"]]["spot_twd"])
    baseline = sum(currency_base.values(), ZERO)
    checks = []
    fees = sum((money(leg["fee_twd"]) for leg in legs), ZERO)

    def bound(rule_id, actual, limit, field, message, comparison=None):
        """加入單一不等式結果，數字展示四位小數，但通過判斷保留完整精度。"""
        checks.append(check(rule_id, actual <= limit if comparison is None else comparison, message, package,
                            field=field, actual=amount(actual), limit=amount(limit), difference=amount(actual - limit)))

    for leg in legs:
        value = money(leg["notional"]) * money(quotes[leg["currency"]]["spot_twd"])
        hedge[leg["exposure_key"]] += money(leg["notional"])
        bank[leg["counterparty_id"]] += value
        # 以部位與銀行分組，既有及新增一起算，換trade_id／拆腿都不重置額度。
        position_bank[(leg["exposure_key"], leg["counterparty_id"])] += value
    for (exposure_key, counterparty), value in sorted(position_bank.items()):
        bound("INT_CONTRACT_NOTIONAL", value, limits["max_single_contract_ratio"] * baseline,
              f"{exposure_key}|{counterparty}", "同部位同銀行既有加新增本金TWD等值上限，禁止拆單重置")
    for row in positions:
        exposure = abs(money(row["net_exposure"]))
        hedged = hedge[row["exposure_key"]]
        bound("INT_HEDGE_CAP", hedged, limits["max_hedge_ratio"] * exposure, row["exposure_key"], "既有加新增避險上限")
        # 超額即失敗；仍以絕對剩餘計顯示數字，不能用負數洗掉總曝險。
        residual[row["currency"]] += abs(exposure - hedged) * money(quotes[row["currency"]]["spot_twd"])
    dynamic = {}
    for currency, base in currency_base.items():
        if not baseline:
            continue
        weight = base / baseline
        cap_ratio = limits["base_currency_residual"] - limits["concentration_penalty"] * weight
        limit = cap_ratio * base
        # 精確比較的交叉乘式避免w_c除法重複小數造成邊界放寬。
        rhs = limits["base_currency_residual"] * baseline * base - limits["concentration_penalty"] * base * base
        bound("INT_DYNAMIC_CURRENCY_RESIDUAL", residual[currency], limit, currency, "依原始曝險集中度計算幣別剩餘上限",
              residual[currency] * baseline <= rhs)
        dynamic[currency] = {"baseline_twd": amount(base), "original_weight": str(weight),
                             "residual_cap_ratio": str(cap_ratio), "residual_limit_twd": amount(limit),
                             "residual_twd": amount(residual[currency])}
    total_residual = sum(residual.values(), ZERO)
    bound("INT_TOTAL_RESIDUAL", total_residual, limits["max_total_residual_ratio"] * baseline, "portfolio", "整體剩餘曝險預算")
    total_hedged = sum(bank.values(), ZERO)
    for name, value in bank.items():
        bound("INT_BANK_CONCENTRATION", value, limits["max_counterparty_share"] * total_hedged, name, "銀行集中度包含既有與新增")
    bound("INT_FEE_BUDGET", fees, limits["max_fee_ratio"] * baseline, "portfolio", "整本費用只計一次")
    scenarios = []
    worst, worst_contract, worst_book = ZERO, ZERO, ZERO
    currencies = sorted(currency_base)
    for values in product(package["limits"]["spot_shocks"], repeat=len(currencies)):
        shocks = dict(zip(currencies, map(money, values)))
        underlying = sum((money(row["net_exposure"]) * money(quotes[row["currency"]]["spot_twd"]) * shocks[row["currency"]]
                          for row in positions), ZERO)
        derivative = ZERO
        for leg in legs:
            spot = money(quotes[leg["currency"]]["spot_twd"])
            pnl = money(leg["notional"]) * (spot * (1 + shocks[leg["currency"]]) - money(leg["forward_rate_twd"]))
            pnl *= 1 if leg["direction"] == "BUY_FOREIGN" else -1
            derivative += pnl
            worst_contract = max(worst_contract, -pnl + money(leg["fee_twd"]))
        worst_book = max(worst_book, -derivative + fees)
        loss = max(ZERO, -(underlying + derivative - fees))
        worst = max(worst, loss)
        scenarios.append({"shocks": {k: str(v) for k, v in shocks.items()}, "loss_twd": amount(loss)})
    bound("INT_PORTFOLIO_STRESS", worst, limits["max_stress_loss_ratio"] * baseline, "portfolio", "共同情境損失上限，非VaR")
    bound("INT_DERIVATIVE_LOSSES", worst_contract, limits["max_contract_loss_ratio"] * baseline, "single_contract", "個別商品損失")
    bound("INT_DERIVATIVE_LOSSES", worst_book, limits["max_derivative_loss_ratio"] * baseline, "derivative_book", "商品整本損失")
    checks.append(check("NO_ACTION", bool(baseline) or not legs, "零曝險不得持有／新增合約", package))
    metrics = {"baseline_exposure_twd": amount(baseline), "total_residual_twd": amount(total_residual),
               "position_bank_notionals_twd": {f"{key}|{bank_id}": amount(value)
                                                for (key, bank_id), value in sorted(position_bank.items())},
               "dynamic_currency_limits": dynamic, "hedged_twd": amount(total_hedged),
               "bank_notionals_twd": {k: amount(v) for k, v in bank.items()}, "fees_twd": amount(fees),
               "worst_stress_loss_twd": amount(worst), "worst_contract_loss_twd": amount(worst_contract),
               "worst_derivative_book_loss_twd": amount(worst_book), "scenarios": scenarios}
    return checks, metrics

