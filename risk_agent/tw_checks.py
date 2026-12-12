"""臺灣 TWD 本位幣、月份曝險的確定性風控工具；不以 LLM 產生財務數值。"""
from collections import defaultdict
from datetime import date, timedelta, timezone
from decimal import Decimal
from itertools import product

from .contracts import parse_time

D = Decimal
ZERO = D("0")


def money(value):
    """將字串金額轉成有限 Decimal；格式與小數位數另由 Schema 限制。"""
    result = D(str(value))
    if not result.is_finite():
        raise ValueError("金額不可為 NaN 或 Infinity")
    return result


def amount(value):
    """將對外金額輸出成四位小數字串；限制與通過判斷使用未四捨五入的 Decimal。"""
    return format(value, ".4f")


def issue(code, status, owner, message, actual=None, limit=None, sources=None):
    """建立具來源與補正責任的檢查結果；空 sources 表示內部技術／政策要求。"""
    return dict(code=code, status=status, owner=owner, message=message,
                actual=actual, limit=limit, source_ids=sources or [])


def positions_from_erp(request):
    """將 erp_report.exposures 轉為計算部位並驗證其業務意義。

    每筆輸出對應一個 exposure_key=法人|月份|幣別，net_exposure 保留原幣金額。
    AR-AP=net：正數為將收到外幣，負數為將支付外幣；不可把名目本金正負混用。
    月報不能推定為月底交割，也不能混不同法人；不包含現金、借款或逾期摘要。
    """
    rows, keys = [], set()
    entity = request["entity"]["entity_id"]
    report = request["erp_report"]
    start = date.fromisoformat(report["as_of_date"])
    # 整數月份便於跨年比較；窗口從截至日所在月份起算，不等同固定90／180天。
    start_index = start.year * 12 + start.month
    for row in report["exposures"]:
        key = f'{row["entity_id"]}|{row["period"]}|{row["currency"]}'
        year, month = map(int, row["period"].split("-"))
        if key in keys or row["entity_id"] != entity or row["functional_currency"] != "TWD":
            raise ValueError("ERP 分組重複、法人不一致或不是 TWD 本位幣")
        if not start_index <= year * 12 + month < start_index + report["horizon_months"]:
            raise ValueError("ERP 到期月份超出請求曆月窗口")
        ar, ap, net = (money(row[k]) for k in ("ar_open", "ap_open", "net_exposure"))
        expected = "NET_INFLOW" if net > 0 else "NET_OUTFLOW" if net < 0 else "BALANCED"
        if ar < 0 or ap < 0 or net != ar - ap or row["direction"] != expected:
            raise ValueError("ERP 應收／應付／淨額／方向不一致")
        keys.add(key)
        rows.append(dict(exposure_key=key, entity_id=entity, period=row["period"],
                         currency=row["currency"], net_exposure=amount(net)))
    return rows


def context_checks(request, policy, evaluated_at):
    """檢查資料是否有資格進入本版模擬工作流，回傳問題清單，空清單表示未發現問題。

    只檢查輸入聲明與時間，不連線 ERP 查真偽，也不動態判讀完整法律適用性。
    ERP 截至日採曆日；生成時間、庫存與市場報價則採實際秒數差。
    LIVE／非臺灣／非TWD 轉人工；即使旗標可傳 LIVE，本版仍不會核准實盤。
    """
    checks = []
    now = parse_time(evaluated_at)
    # 臺灣法規與 ERP 日期採臺北曆日，避免 UTC 午夜造成跨日歧義。
    today = now.astimezone(timezone(timedelta(hours=8))).date()
    entity, report = request["entity"], request["erp_report"]
    if entity["jurisdiction"] != "TW" or entity["functional_currency"] != "TWD" or request["mode"] != "DEMO":
        checks.append(issue("SCOPE", "HUMAN_REVIEW", "HUMAN", "本版只核准臺灣公司 TWD 的模擬方案檔案"))
    if report["status"] == "FAILED" or report["validation_status"] == "FAILED" or any(x["severity"] == "ERROR" for x in report["data_quality_issues"]):
        checks.append(issue("ERP_FAILED", "NEEDS_DATA", "ERP", "ERP 品質失敗，禁止用空明細當成零曝險"))
    elif report["status"] != "COMPLETED" or report["validation_status"] != "PASSED" or any(x["severity"] == "WARNING" for x in report["data_quality_issues"]):
        checks.append(issue("ERP_PARTIAL", "HUMAN_REVIEW", "HUMAN", "部分報表／品質警告須先確認被排除帳款"))
    age_days = (today - date.fromisoformat(report["as_of_date"])).days
    if not 0 <= age_days <= policy["max_erp_age_days"]:
        checks.append(issue("ERP_DATE", "NEEDS_DATA", "ERP", "帳務截至日過期或在未來"))
    for code, stamp, limit, owner in [
        ("ERP_GENERATED", report["generated_at"], policy["max_context_age_seconds"], "ERP"),
        ("INVENTORY_TIME", request["inventory"]["as_of"], policy["max_context_age_seconds"], "ERP"),
        ("MARKET_TIME", request["market"]["as_of"], policy["max_market_age_seconds"], "FX"),
    ]:
        age = (now - parse_time(stamp)).total_seconds()
        if age < 0 or age > limit:
            checks.append(issue(code, "NEEDS_DATA", owner, "資料過期或時間在未來", str(age), str(limit)))
    if request["inventory"]["completeness"] != "CONFIRMED_COMPLETE":
        checks.append(issue("INVENTORY_UNKNOWN", "NEEDS_DATA", "ERP", "需明確確認既有避險完整；未知不得填空代表沒有"))
    if report["existing_hedges_included"]:
        checks.append(issue("DOUBLE_COUNT", "NEEDS_DATA", "ERP", "本契約要求 ERP 原始曝險不含避險，另由 inventory 提供"))
    if not policy["effective_from"] <= today.isoformat() < policy["effective_to"]:
        checks.append(issue("POLICY_DATE", "HUMAN_REVIEW", "HUMAN", "內部政策不在生效區間"))
    return checks


def quote_map(request):
    """建立唯一幣別報價對映；價格口徑固定 TWD／一單位外幣。"""
    rows = request["market"]["quotes"]
    quotes = {x["currency"]: x for x in rows}
    if len(quotes) != len(rows):
        raise ValueError("市場報價幣別重複")
    return quotes


def check_legs(legs, positions, quotes, policy, existing=False):
    """驗證各個合約腿的曝險對應、唯一ID、方向、核准銀行及新增合約報價。

    legs 可為既有或新增，notional 均為正的外幣本金，方向另由 direction 表示。
    既有合約不要求等於現在市場價；新增合約必須吻合凍結的完整遠期報價。
    既有合約異常轉人工，新增配置異常通常交 Opt 修正；報價不符則找 FX 補件。
    """
    checks, ids = [], set()
    mapped = {x["exposure_key"]: x for x in positions}
    status, owner = ("HUMAN_REVIEW", "HUMAN") if existing else ("REVISE", "OPTIMIZATION")
    for leg in legs:
        row = mapped.get(leg["exposure_key"])
        if leg["trade_id"] in ids:
            checks.append(issue("DUPLICATE_LEG", status, owner, "合約 ID 重複"))
        ids.add(leg["trade_id"])
        expected = None if not row else "BUY_FOREIGN" if money(row["net_exposure"]) < 0 else "SELL_FOREIGN"
        if not row or money(row["net_exposure"]) == 0 or leg["currency"] != row["currency"] or leg["period"] != row["period"] or leg["direction"] != expected:
            checks.append(issue("LEG_SCOPE", status, owner, "合約未匹配曝險幣別／月份／方向，禁止投機或跨月沖抵"))
        if leg["counterparty_id"] not in policy["approved_counterparties"]:
            checks.append(issue("BANK_NOT_APPROVED", status, owner, "交易銀行不在模擬核准名單"))
        if not existing and row and row["currency"] in quotes:
            rates = quotes[row["currency"]]["forward_rates"]
            rate = next((x["rate_twd"] for x in rates if x["period"] == row["period"]), None)
            if rate is None or money(rate) != money(leg["forward_rate_twd"]):
                checks.append(issue("FORWARD_QUOTE", "NEEDS_DATA", "FX", "新增遠期須使用同一市場快照的月份完整遠期匯率"))
    return checks


def portfolio_metrics(positions, quotes, legs, policy):
    """回傳 (檢查結果清單, 風險數字)，只計算、不修改資料或執行交易。

    呼叫前須驗證腿與部位匹配；legs 是既有與新增合約的合併清單。
    D0=Σ|原始淨額|×即期匯率，為各種組合預算的固定 TWD 分母。
    唯獨銀行占比的分母是全部避險本金 TWD 等值，不是 D0。
    壓力情境有 2^幣別數 個，三幣別時8個；不是預測機率、VaR 或歷史回測。
    """
    baseline = sum((abs(money(x["net_exposure"])) * money(quotes[x["currency"]]["spot_twd"]) for x in positions), ZERO)
    by_key, bank = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    # 費用依輸入口徑將既有與新增都列入；已付費用是否填0，需由整合層先約定。
    fees = sum((money(x["fee_twd"]) for x in legs), ZERO)
    checks, residuals = [], defaultdict(lambda: ZERO)
    for leg in legs:
        value = money(leg["notional"]) * money(quotes[leg["currency"]]["spot_twd"])
        by_key[leg["exposure_key"]] += money(leg["notional"])
        bank[leg["counterparty_id"]] += value
        limit = baseline * money(policy["max_single_contract_ratio"])
        if value > limit:
            checks.append(issue("CONTRACT_SIZE", "REVISE", "OPTIMIZATION", "單一合約名目本金 TWD 等值超限", amount(value), amount(limit)))
    for row in positions:
        raw = abs(money(row["net_exposure"]))
        hedged = by_key[row["exposure_key"]]
        if hedged > raw * money(policy["max_hedge_ratio"]):
            checks.append(issue("HEDGE_RATIO", "REVISE", "OPTIMIZATION", row["exposure_key"] + " 合計避險超限", amount(hedged), amount(raw * money(policy["max_hedge_ratio"]))))
        # 不使用帶符號淨額直接相減；應付／應收皆先比較絕對本金。
        # 超額避險也不能靠這個絕對值「洗成通過」：上方已另記 HEDGE_RATIO 失敗。
        residuals[row["currency"]] += abs(raw - hedged) * money(quotes[row["currency"]]["spot_twd"])
    for currency, value in residuals.items():
        # 例如USD35%是「美元殘餘 / D0」，不是美元在殘餘組合中的占比或國家風險。
        limit = baseline * money(policy["currency_residual_caps"][currency])
        if value > limit:
            checks.append(issue("CURRENCY_RESIDUAL", "REVISE", "OPTIMIZATION", currency + " 未避險貢獻超限（分母固定為原始總曝險）", amount(value), amount(limit)))
    total = sum(residuals.values(), ZERO)
    if total > baseline * money(policy["max_total_residual_ratio"]):
        checks.append(issue("TOTAL_RESIDUAL", "REVISE", "OPTIMIZATION", "整體剩餘曝險超限", amount(total), amount(baseline * money(policy["max_total_residual_ratio"]))))
    total_hedged = sum(bank.values(), ZERO)
    for name, value in bank.items():
        if total_hedged and value > total_hedged * money(policy["max_counterparty_share"]):
            checks.append(issue("BANK_CONCENTRATION", "REVISE", "OPTIMIZATION", name + " 占全部合約名目本金過高", amount(value / total_hedged), policy["max_counterparty_share"]))
    if fees > baseline * money(policy["max_fee_ratio"]):
        checks.append(issue("FEES", "REVISE", "OPTIMIZATION", "全部合約列入的費用超限"))
    scenarios, currencies = [], sorted(residuals)
    worst_contract_loss, worst_derivative_loss, worst = ZERO, ZERO, ZERO
    # 同幣別各月份採同一衝擊，不同幣別枚舉正負組合；情境內仍會加總／抵銷損益。
    # 這是靜態共同衝擊假設，未建立跨月匯率路徑或估計市場相關性。
    for values in product(policy["spot_shocks"], repeat=len(currencies)):
        shocks = dict(zip(currencies, map(money, values)))
        underlying = sum((money(x["net_exposure"]) * money(quotes[x["currency"]]["spot_twd"]) * shocks[x["currency"]] for x in positions), ZERO)
        derivative = ZERO
        for leg in legs:
            spot = money(quotes[leg["currency"]]["spot_twd"])
            # 買入外幣遠期：N×(壓力匯率-成交價)；賣出則反號，單位皆為TWD。
            pnl = money(leg["notional"]) * (spot * (1 + shocks[leg["currency"]]) - money(leg["forward_rate_twd"])) * (1 if leg["direction"] == "BUY_FOREIGN" else -1)
            derivative += pnl
            worst_contract_loss = max(worst_contract_loss, -pnl + money(leg["fee_twd"]))
        worst_derivative_loss = max(worst_derivative_loss, -derivative + fees)
        loss = max(-(underlying + derivative - fees), ZERO)
        worst = max(worst, loss)
        scenarios.append({"shocks": {c: str(s) for c, s in shocks.items()}, "loss_twd": amount(loss)})
    # 分開看：避險後公司損失、最差單筆商品損失、全部商品損失。
    # 商品本身虧損可能被原始帳款收益抵銷，但仍須遵守另訂的商品損失預算。
    for code, actual, ratio in [
        ("STRESS_LOSS", worst, policy["max_stress_loss_ratio"]),
        ("SINGLE_CONTRACT_LOSS", worst_contract_loss, policy["max_contract_loss_ratio"]),
        ("DERIVATIVE_BOOK_LOSS", worst_derivative_loss, policy["max_derivative_loss_ratio"]),
    ]:
        limit = baseline * money(ratio)
        checks.append(issue(code, "PASS" if actual <= limit else "REVISE", "RISK" if actual <= limit else "OPTIMIZATION", "模擬到期壓力損失上限；不是實際損失、VaR 或法定比例", amount(actual), amount(limit)))
    return checks, {"baseline_exposure_twd": amount(baseline), "residual_by_currency_twd": {c: amount(v) for c, v in residuals.items()}, "total_residual_twd": amount(total), "worst_stress_loss_twd": amount(worst), "scenarios": scenarios}


def governance_checks(evidence, is_public):
    """檢查內控參照是否提供、職務是否分離、適用時是否有評估安排。

    evidence 是整合層提供的模擬聲明；參照存在不代表文件真實或已獲授權。
    本函式不開啟證據文件、不認證操作者，也不驗證過去確實完成定期評估。
    is_public 影響來源標示與評估頻率；其他分工限制仍作為本專案內規檢查。
    """
    checks = []
    source = ["tw_fsc_derivatives"] if is_public else ["tw_internal_policy"]
    for field in ("policy_approval_ref", "procedure_ref", "liquidity_review_ref", "reporting_plan_ref", "register_ref"):
        if not evidence[field]:
            checks.append(issue("GOVERNANCE_MISSING", "HUMAN_REVIEW", "HUMAN", "缺少 " + field, sources=source))
    people = evidence["personnel"]
    if len({people[k]["actor_id"] for k in ("trader", "confirmer", "settler")}) != 3:
        checks.append(issue("DUTY_SEPARATION", "HUMAN_REVIEW", "HUMAN", "交易、確認、交割須不同人（本版採較嚴格內控）", sources=source))
    risk = people["risk_reviewer"]
    if any(risk["department"] == people[k]["department"] or risk["actor_id"] == people[k]["actor_id"] for k in ("trader", "confirmer", "settler")):
        checks.append(issue("RISK_INDEPENDENCE", "HUMAN_REVIEW", "HUMAN", "風險衡量監督人員須與交易作業部門分離", sources=source))
    if is_public and (evidence["hedging_reviews_per_month"] < 2 or not evidence["valuation_schedule_ref"]):
        checks.append(issue("VALUATION_SCHEDULE", "HUMAN_REVIEW", "HUMAN", "公開發行公司業務避險部位須有每月至少兩次評估安排", sources=source))
    return checks
