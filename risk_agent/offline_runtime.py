"""零token測試模式：替換規範取得方式，共用AI模式的記憶、格式、硬檢與送測。"""
from .agent_store import AgentStore
from .ai_settings import AISettings
from .contracts import validate
from .policy_publisher import PolicyPublisher
from .test_delivery import TestDelivery
from .v3_agent import V3RiskAgent
from .v3_utils import utc_now
from .workflow_services import resolve_publisher


class OfflineWorkflow:
    """不建OpenAI client，不呼叫模型／MCP／ERP／法規網站；資料都由本地取得。"""

    def __init__(self, settings=None, store=None, clock=None, delivery=None, erp_verifier=None,
                 policy_path="config/v3_internal_policy.json", profile_path="config/agent_company_profile.json",
                 external_path="config/v3_external_rules.json"):
        """設定可與AI共用SQLite；外部來源不適用於零token離線路徑。"""
        self.settings = settings or AISettings.load()
        self.store, self.clock = store, clock or utc_now
        self.delivery, self.erp_verifier = delivery, erp_verifier
        self.paths = (policy_path, profile_path, external_path)

    def run(self, phase, request=None, reuse_policy=None):
        """與AI相同兩階段及結果封套；不以假的模型冒充AI運作。"""
        owned = self.store is None
        store = self.store or AgentStore(self.settings.database_url)
        try:
            if phase == "publish":
                if reuse_policy:
                    publisher = resolve_publisher(store, reuse_policy, self.clock)
                    package = store.package(reuse_policy)
                    publisher.assert_current(package, self.clock())
                    package = publisher.publish_rules()
                    source = "REUSED_COMPILED_POLICY"
                else:
                    publisher = PolicyPublisher(store, *self.paths, clock=self.clock)
                    package = publisher.publish_rules()
                    store.put_record("local_bundle", package["policy_bundle_id"],
                                     {"paths": [str(path) for path in publisher.paths]})
                    source = "LOCAL_PRESET_RULES"
                # 重新發布不代表法規原文被重新查詢；原來源時間保持不變。
                if reuse_policy and store.get_record("local_bundle", reuse_policy):
                    store.put_record("local_bundle", package["policy_bundle_id"],
                                     store.get_record("local_bundle", reuse_policy))
                output = {"runtime_mode": "OFFLINE", "status": "READY", "policy_package": package,
                          "regulation_source": source, "model_calls": 0, "execution_allowed": False}
            elif phase == "review":
                validate("v3_review_request", request)
                publisher = resolve_publisher(store, request["policy_bundle_id"], self.clock)
                # 本模式明確只用輸入快照，不因為保留ERP URL而啟用遠端。
                from .erp_client import ImportedERPVerifier
                verifier = self.erp_verifier or ImportedERPVerifier(request["erp_context"])
                engine = V3RiskAgent(store, publisher, verifier,
                                     self.delivery or TestDelivery(clock=self.clock), self.clock)
                result = engine.review_and_dispatch(request)
                output = {"runtime_mode": "OFFLINE", "status": result["review"]["decision"],
                          **result, "model_calls": 0, "execution_allowed": False}
            else:
                raise ValueError("未知離線階段")
            return output
        finally:
            if owned:
                store.close()

