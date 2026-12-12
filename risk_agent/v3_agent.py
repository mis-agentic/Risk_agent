"""第二階段控制器：一次接收完整方案，硬性檢查後由Risk直接封裝並送測。"""
from copy import deepcopy
from datetime import datetime
from uuid import uuid4

from .contracts import digest, parse_time, validate
from .v3_checks import check, failed, numeric_checks, validate_context
from .handoff_reader import read_verified_handoff
from .v3_utils import active_until, context_hash, stamp, utc_now, write_new_json


class V3RiskAgent:
    """保留規範、案件與歷史；求解器回報的metrics不具有核准效力。"""

    def __init__(self, store, publisher, erp_verifier, delivery, clock=None):
        """注入ERP驗證器及送測器，離線fixture必須明確選擇，不能網路失敗後降級。"""
        self.store, self.publisher = store, publisher
        self.erp_verifier, self.delivery = erp_verifier, delivery
        self.clock = clock or utc_now

    def _result(self, request, checks, metrics=None, attempt=0, package=None, proof=None):
        """組成統一收據；任何FAIL都直接REJECT，核准僅限模擬方案測試。"""
        proposal = request.get("proposal", {}) if isinstance(request, dict) else {}
        request = request if isinstance(request, dict) else {}
        failures = [x for x in checks if x["status"] == "FAIL"]
        action = failures[0]["required_action"] if failures else "DISPATCH_TO_TESTS"
        if failures and attempt >= (package or {}).get("calibration", {}).get("max_review_attempts", 3):
            action = "STOP_FOR_MANUAL_REVIEW"
        valid = stamp(active_until(package, request)) if package and not failures else None
        result = {
            "contract_version": "3.0", "case_id": str(request.get("case_id", "INVALID"))[:100],
            "review_id": "review-" + uuid4().hex, "decision": "REJECT" if failures else "APPROVE",
            "proposal_id": str(proposal.get("proposal_id", "INVALID"))[:100],
            "proposal_version": proposal.get("version", 0) if type(proposal.get("version", 0)) is int else 0,
            "policy_bundle_id": str(request.get("policy_bundle_id", "UNKNOWN"))[:100],
            "policy_hash": (package or {}).get("policy_hash"), "context_hash": request.get("context_hash") if package else None,
            "evaluated_at": stamp(self.clock()), "valid_until": valid, "review_attempt": attempt,
            "checks": checks, "metrics": metrics, "required_action": action,
            "authorization_scope": "DEMO_PROPOSAL_TEST_ONLY", "execution_allowed": False,
            "erp_verification": proof,
        }
        validate("v3_review_result", result)
        return result

    def _reject(self, request, code, message, package=None, category="POLICY_INVALID", action="REBUILD_CONTEXT"):
        """建立不核准、不輸出、不送測的失敗收據。"""
        return self._result(request, [check(code, False, message[:450], package,
                                            category=category, action=action)], package=None)

    def review(self, request):
        """先驗格式、版本與上下文，再由受信任ERP驗證器確認來源並獨立計算。"""
        try:
            validate("v3_review_request", request)
        except (ValueError, TypeError) as exc:
            # 不把完整不可信輸入存進檔案；格式錯誤不會產生核准payload。
            return self._reject(request, "INPUT_SCHEMA", str(exc), category="MISSING_DATA")
        package = self.store.package(request["policy_bundle_id"])
        if not package:
            return self._reject(request, "UNKNOWN_POLICY_BUNDLE", "找不到Risk發布的規範包")
        try:
            self.publisher.assert_current(package, self.clock())
        except (ValueError, OSError, KeyError) as exc:
            return self._reject(request, "POLICY_INVALID", str(exc))
        if request["policy_hash"] != package["policy_hash"] or request["company_profile_hash"] != package["company_profile_hash"]:
            return self._reject(request, "POLICY_BINDING", "政策或公司設定識別不一致")
        checks, positions, quotes = validate_context(request, package, stamp(self.clock()))
        if failed(checks):
            return self._result(request, checks, package=package)
        request_hash = digest(request)
        with self.store.transaction():
            history = self.store.history(request["case_id"])
            for old_request, old_result in history:
                if digest(old_request) == request_hash:
                    return old_result
                if old_request["proposal"]["version"] == request["proposal"]["version"]:
                    return self._reject(request, "VERSION_REUSED", "同一版本不可更換內容，請增加版本")
            bound = self.store.case(request["case_id"])
            if bound and bound != (request["context_hash"], request["proposal"]["proposal_id"]):
                return self._reject(request, "CASE_CONTEXT_CHANGED", "同案不可更換資料或提案識別；請建立新案件")
            maximum = package["calibration"]["max_review_attempts"]
            if len(history) >= maximum or (history and history[-1][1]["required_action"] != "REOPTIMIZE"):
                return self._reject(request, "CASE_CLOSED", "案件已核准、已封閉或已達重算上限", action="STOP_FOR_MANUAL_REVIEW")
            if history and request["proposal"]["version"] <= history[-1][0]["proposal"]["version"]:
                return self._reject(request, "VERSION_NOT_INCREASING", "版本必須大於上一輪")
            try:
                proof = self.erp_verifier.verify(request["erp_context"])
            except (ValueError, OSError) as exc:
                return self._reject(request, "ERP_VERIFICATION", str(exc), category="MISSING_DATA")
            self.store.bind_case(request)
            numeric, metrics = numeric_checks(positions, quotes, request["inventory"]["existing_hedges"] + request["proposal"]["legs"], package)
            checks.extend(numeric)
            status = request["proposal"]["solve_status"]
            checks.append(check("SOLVER_STATUS", status in {"OPTIMAL", "FEASIBLE", "NO_ACTION"},
                                "無可行解直接退回，不放寬規則", package, category="INFEASIBLE"))
            is_zero = metrics["baseline_exposure_twd"] == "0.0000"
            checks.append(check("SOLVER_NO_ACTION", (status == "NO_ACTION") == is_zero,
                                "零曝險須NO_ACTION，非零曝險須有可行方案", package))
            result = self._result(request, checks, metrics, len(history) + 1, package, proof)
            self.store.save_review(request_hash, request, result)
            return result

    def _guard_dispatch(self, request, result, package):
        """匯出時再次確認最新審查、來源、政策及資料時效，避免舊許可被重新使用。"""
        self.publisher.assert_current(package, self.clock())
        if parse_time(result["valid_until"]) < self.clock():
            raise ValueError("核准結果已過期")
        history = self.store.history(request["case_id"])
        if not history or history[-1][1]["review_id"] != result["review_id"]:
            raise ValueError("只有最新審查可送測")
        checks, _, _ = validate_context(request, package, stamp(self.clock()))
        if failed(checks):
            raise ValueError("送測前上下文已失效")

    def review_and_dispatch(self, request):
        """公開主入口：REJECT只回收據；APPROVE由Risk自行建立核准包並啟動測試。"""
        result = self.review(request)
        if result["decision"] != "APPROVE":
            return {"review": result, "delivery": None}
        # 從DB回讀，不能讓呼叫者更換「剛剛審過」的內容。
        saved_request, saved_result = self.store.saved_review(result["review_id"])
        package = self.store.package(saved_request["policy_bundle_id"])
        try:
            self._guard_dispatch(saved_request, saved_result, package)
            cached = self.store.delivery(result["review_id"])
            if cached:
                if cached["status"] == "PASSED":
                    read_verified_handoff(cached["manifest_path"], stamp(self.clock()))
                return {"review": saved_result, "delivery": cached}
            payload = {
                "contract_version": "3.0", "scope": "DEMO_PROPOSAL_TEST_ONLY", "execution_allowed": False,
                "review": saved_result, "policy_package": package, "review_request": saved_request,
                "source_run_id": saved_request["erp_context"]["report"]["run_id"],
                "proposal_hash": digest(saved_request["proposal"]), "legal_coverage": package["legal_coverage"],
                "erp_verification": saved_result["erp_verification"],
            }
            validate("v3_approved_test_bundle", payload)
            directory = "artifacts/outbox/" + saved_request["case_id"] + "/" + result["review_id"]
            write_new_json(directory + "/approved_payload.json", payload)
            manifest = {
                "contract_version": "3.0", "case_id": saved_request["case_id"], "review_id": result["review_id"],
                "payload_file": "approved_payload.json", "approved_payload_sha256": digest(payload),
                "valid_until": result["valid_until"], "execution_allowed": False,
            }
            validate("v3_manifest", manifest)
            path = write_new_json(directory + "/manifest.json", manifest)
            receipt = self.delivery.dispatch(path, evaluated_at=stamp(self.clock()))
            validate("v3_test_receipt", receipt)
        except (ValueError, OSError) as exc:
            receipt = self.delivery.failure(result["review_id"], str(exc), stamp(self.clock()))
        self.store.save_delivery(result["review_id"], receipt)
        return {"review": saved_result, "delivery": receipt}

