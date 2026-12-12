"""唯讀ERP驗證轉接：重放原請求／冪等鍵，不替ERP新增欄位或執行原始SQL。"""
import json
from copy import deepcopy
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .contracts import digest, read_json
from .v3_utils import risk_path


class ERPVerificationError(ValueError):
    """ERP無法確認或保存報表不一致；不得默默降級成離線。"""


class NoERPRedirect(HTTPRedirectHandler):
    """含API key的請求禁止重新導向，避免認證標頭被送往其他站點。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """遇到重新導向直接阻擋，由呼叫者修正受信任的ERP設定。"""
        raise ERPVerificationError("ERP入口不允許重新導向")


class RestERPVerifier:
    """網址與API key由部署設定注入，不能由送審者指定任意目標。"""

    def __init__(self, base_url, api_key, timeout=15):
        """遠端必須HTTPS；本機開發允許loopback HTTP。憑證只留記憶體。"""
        parsed = urlparse(base_url)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}):
            raise ValueError("ERP網址須使用HTTPS或本機loopback HTTP")
        if parsed.username or parsed.password:
            raise ValueError("ERP憑證設定錯誤")
        self.base_url, self.api_key, self.timeout = base_url.rstrip("/"), api_key, timeout

    def verify(self, context):
        """POST既有analyze入口；相同tenant/key返回正式保存報表，逐字典比對。"""
        if not self.api_key:
            raise ERPVerificationError("尚未設定ERP_API_KEY，無法確認正式報表")
        request = Request(self.base_url + "/v1/exposures/analyze",
                          data=json.dumps(context["request"]).encode(),
                          headers={"Content-Type": "application/json", "X-API-Key": self.api_key,
                                   "Idempotency-Key": context["idempotency_key"]}, method="POST")
        try:
            with build_opener(NoERPRedirect()).open(request, timeout=self.timeout) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ERPVerificationError("ERP回應超過大小上限")
            report = json.loads(raw)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            # 不回傳HTTP response body或原例外內容，避免憑證／帳務內容出現在日誌。
            raise ERPVerificationError("ERP驗證失敗，請檢查連線、授權及冪等鍵；無離線降級") from exc
        if report != context["report"]:
            raise ERPVerificationError("ERP正式保存報表與送審報表不同")
        return {"mode": "ERP_REST_REPLAY", "run_id": report["run_id"], "report_hash": digest(report),
                "request_scope_verified": True}


class FixtureERPVerifier:
    """顯式離線DEMO；只接受Risk內釘選的完整fixture，不信任送審者任意聲明。"""

    def __init__(self, fixture_path="examples/v3/erp_fixture.json"):
        """保存固定Risk內fixture路徑；無網路自動fallback。"""
        self.fixture_path = risk_path(fixture_path)
        self.fixture = read_json(self.fixture_path)

    def verify(self, context):
        """核對原查詢、冪等鍵與完整報表；不能用刪減後子集縮小分母。"""
        if context != self.fixture:
            raise ERPVerificationError("送審ERP資料與釘選DEMO fixture不一致")
        return {"mode": "PINNED_SYNTHETIC_FIXTURE", "run_id": context["report"]["run_id"],
                "report_hash": digest(context["report"]), "request_scope_verified": True,
                "evidence_level": "SYNTHETIC_DEMO_NOT_LIVE_ERP"}


class ImportedERPVerifier:
    """預設接受送審JSON中的ERP快照，不要求ERP服務；只驗完整性，不宣稱來源認證。"""

    def __init__(self, context):
        """在AI接觸資料前釘選匯入封套，後續不能偷換報表或查詢宣告。"""
        self.context = deepcopy(context)

    def verify(self, context):
        """回報本地匯入證據，明確區分宣告範圍與真正ERP查詢重放。"""
        if context != self.context:
            raise ERPVerificationError("匯入後ERP快照被修改")
        return {"mode": "LOCAL_INPUT_SNAPSHOT", "run_id": context["report"]["run_id"],
                "report_hash": digest(context["report"]), "imported_context_sha256": digest(context),
                "request_scope_verified": False, "evidence_level": "SELF_ATTESTED_LOCAL_IMPORT",
                "scope_basis": "DECLARED_INPUT_NOT_SERVER_REPLAY"}

