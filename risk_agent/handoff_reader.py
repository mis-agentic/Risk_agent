"""供測試端使用的Risk所有讀取器：驗雜湊、Schema、綁定資料並獨立重算核准結果。"""
from hashlib import sha256

from .contracts import digest, parse_time, read_json, validate
from .v3_checks import failed, numeric_checks, validate_context
from .v3_sources import verify_snapshot
from .v3_utils import context_hash, package_hash, risk_path


def read_verified_handoff(manifest_path, evaluated_at):
    """讀取Risk內核准包；任何內容、版本、期限或計算不一致即拒絕，不呼叫銀行。"""
    manifest_path = risk_path(manifest_path)
    manifest = read_json(manifest_path)
    validate("v3_manifest", manifest)
    path = manifest_path.parent / manifest["payload_file"]
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != manifest["approved_payload_sha256"]:
        raise ValueError("測試接收的核准內容雜湊不符")
    payload = read_json(path)
    validate("v3_approved_test_bundle", payload)
    package, request, result = (payload[k] for k in ("policy_package", "review_request", "review"))
    if result["decision"] != "APPROVE" or failed(result["checks"]):
        raise ValueError("核准包內有拒絕或失敗紀錄")
    if result["review_id"] != manifest["review_id"] or result["case_id"] != manifest["case_id"]:
        raise ValueError("測試包與manifest案件不一致")
    if request["case_id"] != result["case_id"] or request["policy_bundle_id"] != package["policy_bundle_id"] or result["policy_bundle_id"] != package["policy_bundle_id"] or result["policy_hash"] != package["policy_hash"]:
        raise ValueError("案件或政策識別未完整綁定")
    if result["proposal_id"] != request["proposal"]["proposal_id"] or result["proposal_version"] != request["proposal"]["version"]:
        raise ValueError("提案識別與核准版本不一致")
    if parse_time(manifest["valid_until"]) < parse_time(evaluated_at) or result["valid_until"] != manifest["valid_until"]:
        raise ValueError("核准已過期或期限不一致")
    if package_hash(package) != package["policy_hash"] or request["policy_hash"] != package["policy_hash"]:
        raise ValueError("規範包雜湊不一致")
    if request["company_profile_hash"] != digest(package["company_profile"]) or request["company_profile_hash"] != package["company_profile_hash"]:
        raise ValueError("公司設定不一致")
    if context_hash(request) != request["context_hash"] or result["context_hash"] != request["context_hash"]:
        raise ValueError("計算依據不一致")
    if digest(request["proposal"]) != payload["proposal_hash"] or payload["source_run_id"] != request["erp_context"]["report"]["run_id"]:
        raise ValueError("提案或ERP來源綁定不一致")
    proof = payload["erp_verification"]
    local_import = (proof.get("mode") == "LOCAL_INPUT_SNAPSHOT" and
                    proof.get("evidence_level") == "SELF_ATTESTED_LOCAL_IMPORT" and
                    proof.get("imported_context_sha256") == digest(request["erp_context"]) and
                    payload["scope"] == "DEMO_PROPOSAL_TEST_ONLY" and payload["execution_allowed"] is False)
    if proof != result["erp_verification"] or proof.get("run_id") != payload["source_run_id"] or proof.get("report_hash") != digest(request["erp_context"]["report"]) or (proof.get("request_scope_verified") is not True and not local_import):
        raise ValueError("ERP來源驗證收據不一致")
    for rule in package["external_rules"]:
        verify_snapshot(rule["source"])
        for source in rule.get("supporting_sources", []):
            verify_snapshot(source)
    checks, positions, quotes = validate_context(request, package, evaluated_at)
    if failed(checks):
        raise ValueError("測試重驗上下文失敗")
    numeric, metrics = numeric_checks(positions, quotes, request["inventory"]["existing_hedges"] + request["proposal"]["legs"], package)
    if failed(numeric) or metrics != result["metrics"]:
        raise ValueError("測試重算風控數字不一致")
    return manifest, payload

