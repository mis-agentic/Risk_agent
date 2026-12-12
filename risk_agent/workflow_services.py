"""AI與零token模式共用的資料來源及政策定位；MySQL／REST／MCP都不是預設必要服務。"""
from .erp_client import ImportedERPVerifier, RestERPVerifier
from .policy_publisher import PolicyPublisher


def erp_source_mode(settings):
    """只有明確設定才啟用遠端服務，不因為.env留有URL就自動連線。"""
    return "mcp" if settings.require_erp_mcp else settings.erp_source


def make_erp_verifier(settings, request):
    """預設驗證一次送進來的JSON快照；可選REST或MCP對接，不做失敗後降級。"""
    if erp_source_mode(settings) == "input":
        return ImportedERPVerifier(request["erp_context"])
    return RestERPVerifier(settings.erp_api_url, settings.erp_api_key)


def resolve_publisher(store, bundle_id, clock=None):
    """兩種模式可共用已發布包：離線可反覆驗AI產生的規範，AI也能檢查固定測試規範。"""
    ai_link = store.get_record("ai_bundle", bundle_id)
    if ai_link:
        from .ai_publisher import AIPolicyPublisher
        return AIPolicyPublisher(store, ai_link["paths"], ai_link["original_hashes"], clock)
    local = store.get_record("local_bundle", bundle_id)
    if local:
        return PolicyPublisher(store, *local["paths"], clock=clock)
    raise ValueError("找不到本地記憶中的已發布規範；兩階段需使用同一個Risk資料庫")

