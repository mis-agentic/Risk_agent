"""交易控管口徑與Risk維護的模擬費率；兩模式共用，不接受Opt提供計價來源。"""
import re

from .contracts import parse_time
from .tw_checks import money


NOTIONAL_AGGREGATION = {
    "group_by": ["exposure_key", "counterparty_id"],
    "include_existing": True,
    "include_proposed": True,
    "limit_parameter": "max_single_contract_ratio",
    "unit": "TWD",
}


def validate_notional_rule(rules):
    """拒絕舊的逐筆口徑；同一部位、銀行改trade_id或拆多腿仍是同組。"""
    rule = next((r for r in rules if r["rule_id"] == "INT_CONTRACT_NOTIONAL"), {})
    if rule.get("aggregation") != NOTIONAL_AGGREGATION:
        raise ValueError("30%限制必須按部位及銀行合計既有與新增，請重新發布新版政策")


def validate_fee_schedule(schedule, banks, at=None):
    """驗證Risk費率設定及完整銀行覆蓋；目前只支援每合約固定TWD模擬費用。"""
    if not isinstance(schedule, dict) or schedule.get("mode") != "RISK_FIXED_DEMO":
        raise ValueError("缺少Risk維護的模擬費率表；不接受未驗證的銀行報價")
    if (not schedule.get("schedule_id") or schedule.get("currency") != "TWD"
            or schedule.get("calculation") != "PER_CONTRACT"
            or schedule.get("applies_to") != ["EXISTING", "NEW"]):
        raise ValueError("費率版本、幣別、計費單位或適用範圍不完整")
    source = schedule.get("source", {})
    if (not isinstance(source, dict) or source.get("kind") != "INTERNAL_SIMULATION" or not source.get("reference")
            or not source.get("rationale") or source.get("is_bank_quote") is not False):
        raise ValueError("模擬費率必須有Risk設定來源、理由，且不得冒稱銀行報價")
    try:
        start, end = (parse_time(schedule[key]) for key in ("effective_from", "effective_to"))
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("費率表須有含時區的有效期間") from exc
    if start >= end or (at is not None and not start <= at < end):
        raise ValueError("Risk費率表未生效或已過期")
    entries = schedule.get("entries", [])
    if not isinstance(entries, list):
        raise ValueError("費率項目格式錯誤")
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("費率項目必須是物件")
        key = (entry.get("counterparty_id"), entry.get("product"))
        value = entry.get("fee_twd")
        if key in seen or key[0] not in banks or key[1] != "deliverable_forward":
            raise ValueError("費率項目重複或包含不支援銀行／商品")
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,16}\.[0-9]{4}", value):
            raise ValueError("費率必須是非負TWD四位小數字串")
        seen.add(key)
    if seen != {(bank, "deliverable_forward") for bank in banks}:
        raise ValueError("核准銀行缺少費率；缺值不能當成免費")


def expected_fee(schedule, bank, product):
    """依已驗證Risk費率表查應付費用；沒有對應項目就阻擋，不預設為0。"""
    entry = next((r for r in schedule["entries"]
                  if r["counterparty_id"] == bank and r["product"] == product), None)
    if entry is None:
        raise ValueError("找不到合約對應的Risk費率")
    return money(entry["fee_twd"])
