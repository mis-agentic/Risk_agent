"""第一階段：不接收ERP資料，發布公式、外規來源、內規理由及下游必需欄位。"""
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

from .contracts import ROOT, digest, parse_time, read_json, validate
from .tw_checks import money
from .v3_sources import verify_snapshot
from .v3_utils import package_hash, risk_path, stamp, utc_now
from .trade_controls import validate_fee_schedule, validate_notional_rule

DEFAULT_POLICY = "config/v3_internal_policy.json"
DEFAULT_PROFILE = "config/v3_company_profile.json"
DEFAULT_EXTERNAL = "config/v3_external_rules.json"


class PolicyPublisher:
    """版本化規範發布器；目前限定DEMO，法規文字／比例不由LLM即時改寫。"""

    def __init__(self, store, policy_path=DEFAULT_POLICY, profile_path=DEFAULT_PROFILE,
                 external_path=DEFAULT_EXTERNAL, clock=None):
        """保存Risk內設定路徑及時鐘，發布／送測前重新讀取以偵測政策變更。"""
        self.store = store
        self.paths = tuple(risk_path(p) for p in (policy_path, profile_path, external_path))
        self.clock = clock or utc_now

    def definition(self):
        """讀取完整設定並檢查公式係數、來源快照與模擬範圍，回傳定義及hash。"""
        policy, profile, external = (read_json(p) for p in self.paths)
        if policy["status"] != "APPROVED_DEMO" or profile["mode"] != "DEMO":
            raise ValueError("本版僅發布APPROVED_DEMO政策")
        if profile["jurisdiction"] != "TW" or profile["functional_currency"] != "TWD" or profile["is_public_company"] is not True:
            raise ValueError("公司適用性未確認；本情境限定臺灣一般非金融業公開發行公司DEMO")
        if profile["execution_allowed"] is not False or profile["authorization_scope"] != "DEMO_PROPOSAL_TEST_ONLY" or profile["allowed_products"] != ["deliverable_forward"] or set(profile["currencies"]) != {"USD", "EUR", "JPY"}:
            raise ValueError("公司設定超出已實作的商品、幣別或授權範圍")
        if type(policy["max_review_attempts"]) is not int or not 1 <= policy["max_review_attempts"] <= 10:
            raise ValueError("重算次數需為1到10次")
        if type(policy["package_ttl_seconds"]) is not int or not 1 <= policy["package_ttl_seconds"] <= 86400:
            raise ValueError("規範有效時間需為1到86400秒")
        if not all(type(policy["freshness"][name]) is int and policy["freshness"][name] >= 0 for name in ("market_max_age_seconds", "erp_generated_max_age_seconds", "inventory_max_age_seconds", "erp_as_of_max_calendar_days")):
            raise ValueError("資料時效必須是非負整數")
        limits = policy["limits"]
        for name, value in limits.items():
            if name != "spot_shocks" and not 0 < money(value) <= 1:
                raise ValueError("政策比例必須介於0與1")
        low = money(limits["base_currency_residual"]) - money(limits["concentration_penalty"])
        if low < 1 - money(limits["max_hedge_ratio"]) or low <= 0:
            raise ValueError("動態剩餘限制與最高避險比例先天衝突")
        if money(limits["max_total_residual_ratio"]) < 1 - money(limits["max_hedge_ratio"]):
            raise ValueError("整體剩餘預算與最高避險比例先天衝突")
        if set(limits["spot_shocks"]) != {"-0.10", "0.10"}:
            raise ValueError("尚未支援其他情境衝擊定義")
        if len(set(policy["approved_counterparties"])) < 2:
            raise ValueError("需至少兩家不同的核准銀行")
        if money(limits["max_counterparty_share"]) * len(set(policy["approved_counterparties"])) < 1:
            raise ValueError("核准銀行數量與集中度預算先天衝突")
        expected = {"INT_HEDGE_CAP", "INT_DYNAMIC_CURRENCY_RESIDUAL", "INT_TOTAL_RESIDUAL",
                    "INT_CONTRACT_NOTIONAL", "INT_BANK_CONCENTRATION", "INT_FEE_BUDGET",
                    "INT_PORTFOLIO_STRESS", "INT_DERIVATIVE_LOSSES"}
        if {r["rule_id"] for r in policy["rules"]} != expected or not all(r.get("rationale") for r in policy["rules"]):
            raise ValueError("內規缺少已實作規則或理由")
        validate_notional_rule(policy["rules"])
        validate_fee_schedule(policy.get("fee_schedule"), policy["approved_counterparties"])
        self.validate_external(external, profile)
        template = read_json(ROOT / "config/v3_contract_template.json")
        definition = {"policy": policy, "profile": profile, "external": external, "template": template}
        return definition, digest(definition)

    def validate_external(self, external, profile):
        """固定DEMO目錄驗證；AI子類改以原文引用與可執行斷言驗證，不使用固定答案。"""
        required = {"TW_FSC_19_PROGRAM_LIMITS", "TW_FSC_20_ROLE_AND_REVIEW",
                    "TW_FSC_21_22_SUPERVISION_RECORDS", "TW_CBC_SETTLEMENT_OBLIGATIONS"}
        if {r["rule_id"] for r in external["rules"]} != required:
            raise ValueError("法規目錄缺少必要規則")
        for rule in external["rules"]:
            source = rule["source"]
            if source["review_status"] not in {"VERIFIED_REFERENCE_DEMO", "HUMAN_CONFIRMED"}:
                raise ValueError("未驗證來源不能發布")
            if not all(source.get(k) for k in ("authority", "title", "article", "retrieved_at", "law_revision_date")):
                raise ValueError("法規來源缺少人工比對資訊")
            verify_snapshot(source)
            for extra in rule.get("supporting_sources", []):
                if extra.get("review_status") not in {"VERIFIED_REFERENCE_DEMO", "HUMAN_CONFIRMED"}:
                    raise ValueError("補充來源尚未核對，不能發布")
                verify_snapshot(extra)

    def assert_current(self, package, at=None):
        """確認已發布包仍符合目前設定與期限；變更後需重新發布與新案件。"""
        definition, hashed = self.definition()
        if package_hash(package) != package["policy_hash"] or digest(definition["profile"]) != package["company_profile_hash"]:
            raise ValueError("規範包內容或公司設定不同")
        expected = digest(definition)
        if package["calibration"]["definition_hash"] != expected:
            raise ValueError("政策或來源已變動，需重新發布")
        now = at or self.clock()
        if not parse_time(package["issued_at"]) <= now <= parse_time(package["valid_until"]):
            raise ValueError("規範包不在有效期間")
        validate_fee_schedule(package["proposal_contract"].get("fee_schedule"),
                              package["proposal_contract"]["allowed_counterparties"], now)
        return hashed

    def publish_rules(self):
        """建立並保存READY規範包，不收ERP／FX／庫存，亦不預先計算曝險額度。"""
        definition, hashed = self.definition()
        policy, profile, external = (definition[k] for k in ("policy", "profile", "external"))
        now = self.clock()
        if not parse_time(policy["effective_from"]) <= now < parse_time(policy["effective_to"]):
            raise ValueError("政策不在生效期間")
        validate_fee_schedule(policy["fee_schedule"], policy["approved_counterparties"], now)
        template = definition["template"]
        keys = ("erp_request_template", "erp_contract", "required_erp_fields", "variable_bindings",
                "derived_variables", "evaluation_contract", "market_requirements", "inventory_requirements",
                "proposal_contract", "delivery_contract", "legal_coverage", "source_import_policy", "hash_contract")
        package = {key: deepcopy(template[key]) for key in keys}
        package["erp_request_template"]["entity_ids"] = [profile["entity_id"]]
        package["proposal_contract"]["allowed_counterparties"] = policy["approved_counterparties"]
        # 費率來自Risk設定，隨政策雜湊一起綁定；Opt不需新增輸入，只須據此填fee_twd。
        package["proposal_contract"]["fee_schedule"] = deepcopy(policy["fee_schedule"])
        package["proposal_contract"]["notional_aggregation"] = deepcopy(
            next(r["aggregation"] for r in policy["rules"] if r["rule_id"] == "INT_CONTRACT_NOTIONAL"))
        # 對外公式參數與實際重算使用同一份limits，避免人工改額度後上下游讀到不同數字。
        bindings = {
            "INT_HEDGE_CAP": {"alpha": "max_hedge_ratio"},
            "INT_DYNAMIC_CURRENCY_RESIDUAL": {"base_residual": "base_currency_residual", "concentration_penalty": "concentration_penalty"},
            "INT_TOTAL_RESIDUAL": {"ratio": "max_total_residual_ratio"},
            "INT_CONTRACT_NOTIONAL": {"ratio": "max_single_contract_ratio"},
            "INT_BANK_CONCENTRATION": {"ratio": "max_counterparty_share"},
            "INT_FEE_BUDGET": {"ratio": "max_fee_ratio"},
            "INT_PORTFOLIO_STRESS": {"ratio": "max_stress_loss_ratio", "spot_shocks": "spot_shocks"},
            "INT_DERIVATIVE_LOSSES": {"single_ratio": "max_contract_loss_ratio", "book_ratio": "max_derivative_loss_ratio"},
        }
        internal_rules = deepcopy(policy["rules"])
        for rule in internal_rules:
            rule["parameters"] = {param: policy["limits"][key] for param, key in bindings[rule["rule_id"]].items()}
            if rule["rule_id"] == "INT_DYNAMIC_CURRENCY_RESIDUAL":
                rule["equivalent_linear_constraint"] = "D0*R_c <= base_residual*D0*D_c - concentration_penalty*D_c^2; data parameters fixed before solving"
        for variable in package["derived_variables"]:
            if variable["symbol"] == "rho_c":
                variable["formula"] = "base_currency_residual - concentration_penalty * w_c"
        package.update(contract_version="3.0", status="READY", policy_bundle_id="policy-" + uuid4().hex,
                       policy_version=policy["version"], company_profile_hash=digest(profile),
                       issued_at=stamp(now), valid_until=stamp(min(now + timedelta(seconds=policy["package_ttl_seconds"]),
                                                                 parse_time(policy["effective_to"]),
                                                                 parse_time(policy["fee_schedule"]["effective_to"]))),
                       scope={k: v for k, v in profile.items() if k not in {"name", "governance_evidence"}},
                       company_profile=profile, external_rules=external["rules"], internal_rules=internal_rules,
                       limits=policy["limits"], freshness=policy["freshness"],
                       calibration={**policy["calibration"], "definition_hash": hashed,
                                    "max_review_attempts": policy["max_review_attempts"]})
        package["policy_hash"] = package_hash(package)
        validate("v3_policy_package", package)
        with self.store.transaction():
            self.store.save_package(package, hashed)
        return package

