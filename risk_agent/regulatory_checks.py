"""AI法規要求的有限檢查語言。模型不能修改內規係數或執行任意表達式。"""
ALLOWED_EVIDENCE = {
    "policy_approval_ref", "procedure_ref", "liquidity_review_ref", "reporting_plan_ref",
    "register_ref", "valuation_schedule_ref", "supervision_ref", "audit_plan_ref",
    "personnel", "hedging_reviews_per_month",
}
SUPPORTED_KINDS = {"EVIDENCE_PRESENT", "DISTINCT_ROLES", "RISK_INDEPENDENCE", "MIN_HEDGING_REVIEWS", "LIMITS_DEFINED"}


def normalized(value):
    """以可比較字串表示已知事實；None永遠是未知，不能當成false。"""
    if value is None:
        return None
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower()
    return str(value).lower() if isinstance(value, bool) else str(value)


def conditions_match(conditions, facts):
    """回傳True／False／None；任何必要事實缺漏都保留未知。"""
    if not conditions:
        return None
    results = []
    for condition in conditions:
        actual = facts.get(condition["field"])
        if actual is None:
            return None
        results.append(normalized(actual) == normalized(condition["equals"]))
    return all(results)


def validate_assertions(assertions, required_evidence):
    """發布前拒絕未知操作與未知資料欄位，避免描述文字被誤認成已實作檢查。"""
    if not assertions:
        raise ValueError("適用的外規缺少可執行檢查")
    if not set(required_evidence) <= ALLOWED_EVIDENCE:
        raise ValueError("外規需要目前尚未提供的證據欄位")
    for assertion in assertions:
        if assertion["kind"] not in SUPPORTED_KINDS:
            raise ValueError("外規需要尚未支援的檢查方式")
        if not set(assertion["fields"]) <= ALLOWED_EVIDENCE:
            raise ValueError("檢查式使用目前沒有的證據欄位")
        if assertion["kind"] == "MIN_HEDGING_REVIEWS" and (type(assertion["threshold"]) is not int or not 1 <= assertion["threshold"] <= 52):
            raise ValueError("評估次數門檻尚未明確")


def evaluate_assertions(rule, evidence, limits, facts):
    """對AI已引用、編譯的條件進行確定性比對，不讀LLM自稱is_compliant。"""
    if conditions_match(rule["applicability_conditions"], facts) is not True:
        return False
    assertions = rule["assertions"]
    validate_assertions(assertions, rule["required_evidence"])
    if any(evidence.get(key) is None for key in rule["required_evidence"]):
        return False
    people = evidence["personnel"]
    operations = [people[role] for role in ("trader", "confirmer", "settler")]
    for assertion in assertions:
        kind = assertion["kind"]
        if kind == "EVIDENCE_PRESENT" and any(evidence.get(key) in (None, "", [], {}) for key in assertion["fields"]):
            return False
        if kind == "DISTINCT_ROLES" and len({p["actor_id"] for p in operations}) != 3:
            return False
        if kind == "RISK_INDEPENDENCE":
            risk = people["risk_reviewer"]
            if any(risk["actor_id"] == person["actor_id"] or risk["department"] == person["department"] for person in operations):
                return False
        if kind == "MIN_HEDGING_REVIEWS" and (evidence["hedging_reviews_per_month"] < assertion["threshold"] or not evidence["valuation_schedule_ref"]):
            return False
        if kind == "LIMITS_DEFINED" and (not evidence["policy_approval_ref"] or not evidence["procedure_ref"] or
             any(key not in limits for key in ("max_single_contract_ratio", "max_contract_loss_ratio", "max_derivative_loss_ratio"))):
            return False
    return True

