"""AI研究完成後發布既有3.0交換格式；硬檢內規保持，外規來自本輪有引用的研究。"""
from copy import deepcopy

from .contracts import ROOT, digest, read_json
from .policy_publisher import PolicyPublisher
from .regulatory_checks import conditions_match, validate_assertions
from .v3_sources import verify_snapshot
from .v3_utils import risk_path, write_new_json


class AIPolicyPublisher(PolicyPublisher):
    """覆寫外規驗證來源，禁止把DEMO整理好的四組規則當作AI研究結果。"""

    def __init__(self, store, paths, original_hashes, clock=None):
        """使用本輪不可覆寫的研究檔與政策副本，並保存原設定hash以便後續失效判斷。"""
        super().__init__(store, *paths, clock=clock)
        self.original_hashes = original_hashes

    @classmethod
    def from_research(cls, store, catalog_path, run_id, clock=None):
        """組成同一案件的政策／公司副本；原始設定變更時舊規範包需重新產生。"""
        policy = read_json(ROOT / "config/v3_internal_policy.json")
        profile = read_json(ROOT / "config/agent_company_profile.json")
        original = {"policy": digest(policy), "profile": digest(profile)}
        policy = deepcopy(policy)
        policy["version"] += "-AI-" + run_id[-16:]
        directory = "artifacts/agent/" + run_id
        policy_path = write_new_json(directory + "/internal_policy.json", policy)
        profile_path = write_new_json(directory + "/company_profile.json", profile)
        return cls(store, [policy_path, profile_path, catalog_path], original, clock)

    def validate_external(self, external, profile):
        """逐條核對AI引用、已知適用條件與允許的檢查；不以固定rule_id選答案。"""
        if external.get("mode") != "AI_RESEARCH" or not external.get("rules"):
            raise ValueError("AI主線必須使用AI原文研究目錄")
        facts = profile["regulatory_facts"]
        if facts.get("jurisdiction") != profile["jurisdiction"] or facts.get("is_public_company") != profile["is_public_company"]:
            raise ValueError("公司法律事實與公司設定矛盾")
        if facts.get("product") not in profile["allowed_products"] or facts.get("purpose") != "BUSINESS_HEDGING" or facts.get("is_financial_institution") is not False:
            raise ValueError("公司／交易事實超出本版可驗證範圍")
        for rule in external["rules"]:
            if rule.get("origin") != "AI_RESEARCH":
                raise ValueError("AI主線不接受固定DEMO規則替代研究")
            if conditions_match(rule["applicability_conditions"], facts) is not True:
                raise ValueError("法規適用性未能由公司事實確認")
            if rule["enforcement_stage"] == "PRE_TEST_PROPOSAL":
                validate_assertions(rule["assertions"], rule["required_evidence"])
            elif rule["enforcement_stage"] != "DEFERRED_TO_EXECUTION":
                raise ValueError("外規檢查階段未支援")
            sources = [rule["source"], *rule.get("supporting_sources", [])]
            for source in sources:
                if source.get("review_status") != "AI_EXTRACTED_CITED":
                    raise ValueError("缺少AI已閱讀引用的原文")
                verify_snapshot(source)
            for citation in rule["citations"]:
                document = self.store.get_record("document", citation["document_id"])
                if not document or " ".join(citation["quote"].split()) not in document["text"]:
                    raise ValueError("已發布研究引用無法重建")

    def assert_current(self, package, at=None):
        """AI不能沿用已被公司設定或內規更新取代的包；不默默更改既有上下文。"""
        if digest(read_json(ROOT / "config/v3_internal_policy.json")) != self.original_hashes["policy"]:
            raise ValueError("公司內規已更新，需重新研究發布")
        if digest(read_json(ROOT / "config/agent_company_profile.json")) != self.original_hashes["profile"]:
            raise ValueError("公司法律身分／治理設定已更新")
        return super().assert_current(package, at)

    def publish_rules(self):
        """沿用既有硬限制與格式，來源標記為AI工具研究而非固定DEMO載入。"""
        with self.store.transaction():
            package = super().publish_rules()
            self.store.put_record("ai_bundle", package["policy_bundle_id"], {
                "paths": [str(p) for p in self.paths], "original_hashes": self.original_hashes,
                "research_run_id": read_json(self.paths[2])["run_id"]})
        return package

