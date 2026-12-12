"""v2：臺灣月份曝險的事前限制與方案檔案匯出閘門。

資料流：ERP／FX／既有合約 → prepare → Optimization → review → export_file。
這三個入口是本地 Python 方法，由 CLI 或未來整合層呼叫；本模組沒有
HTTP、MCP、A2A 服務、模型呼叫或背景排程，也不會自行取得 ERP／市場資料。
prepare 先說明規則，review 檢查實際方案，export_file 只寫入核准的模擬 JSON。
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from .contracts import digest, parse_time, validate
from .tw_checks import (ZERO, amount, check_legs, context_checks, governance_checks,
                        issue, money, portfolio_metrics, positions_from_erp, quote_map)


def next_action(status):
    """將狀態轉成整合層應執行的動作代碼；回傳代碼，不實際通知其他 Agent。"""
    return {"PREPARED": "OPTIMIZE", "APPROVE": "EXPORT_APPROVED_PAYLOAD", "REVISE": "REOPTIMIZE",
            "NEEDS_DATA": "REFRESH_INPUT", "HUMAN_REVIEW": "ESCALATE"}[status]


def decision_from(checks, default):
    """以人工覆核 > 補資料 > 重算的優先級合併結果。

    default 由階段決定：prepare 用 PREPARED，review 用 APPROVE。
    PASS 不會抵銷失敗；checks 也不是每項檢查都產生一個 PASS 的完整清單。
    """
    statuses = {x["status"] for x in checks}
    return next((x for x in ("HUMAN_REVIEW", "NEEDS_DATA", "REVISE") if x in statuses), default)


class TaiwanRiskAgent:
    """共用政策與案件記憶的兩階段控制器；目前為確定性工作流，非已接模型的 Agent。"""

    def __init__(self, store, policy, clock=None):
        """載入經 Schema 驗證的 v2 模擬內規，深拷貝並保存不可變政策版本。"""
        validate("tw_policy", policy)
        self.store, self.policy = store, deepcopy(policy)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.store.save_policy(digest(self.policy), self.policy)

    def now(self):
        """取得實際／注入的評估時鐘；固定時鐘僅供模擬，不延長資料期限。"""
        return self.clock().isoformat().replace("+00:00", "Z")

    def prepare(self, request):
        """第一步：固定一份可計算的案件，提供 Optimization 建模資料。

        輸入為 tw_phase1_input：entity、erp_report、inventory、market 等字典。
        輸出為 tw_phase1_output：可用限制／凍結資料，或補件／人工處理原因。
        會保存案件；相同 case_id 只接受同資料與同政策。格式不符直接拋
        ValueError，業務資料問題則回傳結構化狀態。此方法不呼叫求解器。
        """
        validate("tw_phase1_input", request)
        # 包的識別同時包含輸入及政策；context_hash 只包含輸入，policy_hash 另存。
        hashed = digest({"input": request, "policy": self.policy})
        prior = self.store.case(request["case_id"])
        if prior:
            if prior[0] != hashed:
                raise ValueError("案件已綁定其他資料／政策，請建立新 case_id")
            # 重送取回歷史包，不延長期限，也不代表現在仍可用；後續階段另驗時效。
            return prior[2]
        now, policy = self.now(), self.policy
        checks = context_checks(request, policy, now)
        positions, quotes = [], {}
        try:
            positions, quotes = positions_from_erp(request), quote_map(request)
            for row in positions:
                if row["currency"] not in policy["currency_residual_caps"]:
                    raise ValueError("此版僅支援 USD/EUR/JPY；其他幣別需先發布政策與情境")
                if row["currency"] not in quotes:
                    raise ValueError("缺少曝險幣別 TWD 即期報價")
                rates = quotes[row["currency"]]["forward_rates"]
                if len({x["period"] for x in rates}) != len(rates):
                    raise ValueError("同幣別遠期月份重複")
                if row["period"] not in {x["period"] for x in rates}:
                    raise ValueError("缺少曝險月份完整遠期報價")
            # 既有合約是已存在的事實；若不匹配或銀行未知，不能只要求 Opt 改掉它。
            checks.extend(check_legs(request["inventory"]["existing_hedges"], positions, quotes, policy, existing=True))
        except ValueError as exc:
            checks.append(issue("INPUT_SEMANTICS", "NEEDS_DATA", "ERP_FX", str(exc)))
        constraints = None
        if not checks:
            # D0 固定以每個月份桶的原始淨額絕對值換算 TWD，不跨月／跨幣別先抵銷。
            baseline = sum((abs(money(x["net_exposure"])) * money(quotes[x["currency"]]["spot_twd"]) for x in positions), ZERO)
            if not baseline:
                checks.append(issue("NO_EXPOSURE", "HUMAN_REVIEW", "HUMAN", "沒有非零曝險，無需產生避險提案"))
            else:
                buckets = []
                for row in positions:
                    existing = sum((money(h["notional"]) for h in request["inventory"]["existing_hedges"] if h["exposure_key"] == row["exposure_key"]), ZERO)
                    # 「最多可新增」= 該桶總避險上限 - 已有避險，不是曝險的90%再買一次。
                    cap = abs(money(row["net_exposure"])) * money(policy["max_hedge_ratio"])
                    if existing > cap:
                        checks.append(issue("EXISTING_OVERHEDGE", "HUMAN_REVIEW", "HUMAN", "既有合約已超限，不能靠新增合約修正"))
                    buckets.append({**row, "existing_notional": amount(existing), "max_new_notional": amount(max(cap-existing, ZERO)),
                                    "required_direction": "BUY_FOREIGN" if money(row["net_exposure"]) < 0 else "SELL_FOREIGN"})
                constraints = {
                    "valuation_currency": "TWD", "denominator_basis": "SUM_ABS_NET_BUCKETS_AT_FROZEN_SPOT",
                    "baseline_exposure_twd": amount(baseline), "bucket_constraints": buckets,
                    "currency_residual_limits_twd": {c: amount(baseline*money(r)) for c,r in policy["currency_residual_caps"].items()},
                    "total_residual_limit_twd": amount(baseline*money(policy["max_total_residual_ratio"])),
                    "stress_loss_limit_twd": amount(baseline*money(policy["max_stress_loss_ratio"])),
                    "single_contract_limit_twd": amount(baseline*money(policy["max_single_contract_ratio"])),
                    "contract_loss_limit_twd": amount(baseline*money(policy["max_contract_loss_ratio"])),
                    "derivative_book_loss_limit_twd": amount(baseline*money(policy["max_derivative_loss_ratio"])),
                    "fee_limit_twd": amount(baseline*money(policy["max_fee_ratio"])),
                    "max_counterparty_share": policy["max_counterparty_share"],
                    "approved_counterparties": policy["approved_counterparties"],
                    "spot_shocks": policy["spot_shocks"], "scenario_method": "ALL_CURRENCY_SIGN_COMBINATIONS",
                    "allowed_products": ["deliverable_forward"], "maturity_basis": "ERP_MONTH_BUCKET_NOT_BANK_ORDER",
                }
        status = decision_from(checks, "PREPARED")
        if status != "PREPARED":
            constraints = None
        # 任一依據先到期，整份包即到期。ERP 截至日另由 context_checks 以臺北日期檢查。
        valid = min(parse_time(now)+timedelta(seconds=policy["bundle_ttl_seconds"]),
                    parse_time(request["market"]["as_of"])+timedelta(seconds=policy["max_market_age_seconds"]),
                    parse_time(request["inventory"]["as_of"])+timedelta(seconds=policy["max_context_age_seconds"]),
                    parse_time(request["erp_report"]["generated_at"])+timedelta(seconds=policy["max_context_age_seconds"]),
                    parse_time(policy["effective_to"]+"T00:00:00+08:00"))
        result = dict(schema_version="2.0", case_id=request["case_id"], status=status,
                      constraint_bundle_id="twbundle-"+hashed, context_hash=digest(request), policy_version=policy["version"],
                      policy_hash=digest(policy), created_at=now, valid_until=valid.isoformat(),
                      constraints=constraints, checks=checks, source_run_id=request["erp_report"]["run_id"],
                      optimization_inputs={"market":request["market"],"existing_hedges":request["inventory"]["existing_hedges"],
                                           "erp_provenance":request["erp_report"]["provenance"]} if status == "PREPARED" else None,
                      # 這裡只是附上政策內的義務說明，沒有即時抓法規或完成所有法律判斷。
                      regulatory_obligations=policy["regulatory_obligations"], next_action=next_action(status),
                      execution_allowed=False)
        validate("tw_phase1_output", result)
        self.store.save_case(hashed, request, result)
        return result

    def review(self, request):
        """第二步：載入同一份案件，獨立審查 Opt 的新增合約及治理聲明。

        輸入須符合 tw_phase2_input，proposal.legs 僅含新增合約，不重複附既有合約。
        回傳 tw_phase2_output：決定、原因、可用時的風險數字與核准匯出內容。
        所有審查均保存到 SQLite；APPROVE 只許可模擬方案檔案，不是下單權限。
        相同請求重送回傳歷史結果；若已過期，真正的匯出入口仍會拒絕。
        """
        validate("tw_phase2_input", request)
        saved = self.store.case(request["case_id"])
        if not saved:
            raise ValueError("請先執行 v2 prepare")
        _, context, bundle = saved
        if bundle.get("schema_version") != "2.0":
            raise ValueError("v1 與 v2 契約不可混用")
        request_hash = digest(request)
        history = self.store.reviews(request["case_id"])
        for previous_hash, old, result in history:
            if previous_hash == request_hash:
                # 冪等重送，不重新計算或增加次數；時間欄位也是當時的審查時間。
                return result
            if (old["proposal"]["proposal_id"],old["proposal"]["version"]) == (request["proposal"]["proposal_id"],request["proposal"]["version"]):
                raise ValueError("同一提案版本不得修改，請增加 version")
        now, policy = self.now(), self.policy
        checks = context_checks(context, policy, now)
        if bundle["status"] != "PREPARED":
            checks.append(issue("NOT_PREPARED", "HUMAN_REVIEW", "HUMAN", "第一步尚未就緒"))
        if bundle["context_hash"] != request["context_hash"] or bundle["constraint_bundle_id"] != request["constraint_bundle_id"]:
            checks.append(issue("BUNDLE_MISMATCH", "NEEDS_DATA", "OPTIMIZATION", "限制包或案件內容不一致"))
        if bundle["policy_hash"] != digest(policy):
            checks.append(issue("POLICY_CHANGED", "HUMAN_REVIEW", "HUMAN", "政策更新，需建立新案件"))
        if parse_time(now) > parse_time(bundle["valid_until"]):
            checks.append(issue("EXPIRED", "NEEDS_DATA", "ERP_FX", "第一步資料／限制包已過期"))
        if request["proposal"]["market_snapshot_id"] != context["market"]["snapshot_id"]:
            checks.append(issue("MARKET_MISMATCH", "NEEDS_DATA", "FX", "提案報價版本與第一步不同"))
        # 只有 REVISE 可在原包有效時升版。APPROVE／補件／人工狀態不自動重新開案。
        if history and (history[-1][2]["decision"] != "REVISE" or request["proposal"]["version"] <= history[-1][1]["proposal"]["version"]):
            checks.append(issue("CASE_CLOSED", "HUMAN_REVIEW", "HUMAN", "案件不可繼續或版本未遞增"))
        checks.extend(governance_checks(request["governance_evidence"], context["entity"]["is_public_company"]))
        positions, quotes, metrics = [], {}, None
        # 資料、版本或治理有問題就不進入數值風險計算，因此 metrics 可能是 null。
        if not any(x["status"] in {"NEEDS_DATA","HUMAN_REVIEW"} for x in checks):
            positions, quotes = positions_from_erp(context), quote_map(context)
            old, new = context["inventory"]["existing_hedges"], request["proposal"]["legs"]
            checks.extend(check_legs(new, positions, quotes, policy))
            if {x["trade_id"] for x in old} & {x["trade_id"] for x in new}:
                checks.append(issue("REUSED_TRADE_ID", "REVISE", "OPTIMIZATION", "新增合約 ID 已存在於庫存"))
            if not checks:
                # 合約本身全部匹配後，才把「既有＋新增」整本部位一起重算。
                results, metrics = portfolio_metrics(positions, quotes, old+new, policy)
                checks.extend(results)
        decision = decision_from(checks, "APPROVE")
        # 計算不同請求的總審查次數；預設3次是含第一次，不是額外重試3次。
        attempt = len(history)+1
        if decision == "REVISE" and attempt >= policy["max_review_attempts"]:
            checks.append(issue("RETRY_LIMIT", "HUMAN_REVIEW", "HUMAN", "重算已達上限，不得自動放寬政策"))
            decision = "HUMAN_REVIEW"
        # 唯一被核准匯出的內容由 Risk 組裝；任何欄位改動都會改變 SHA-256。
        payload = {"schema_version":"2.0", "case_id":request["case_id"],
                   "constraint_bundle_id":bundle["constraint_bundle_id"], "context_hash":bundle["context_hash"],
                   "policy_version":bundle["policy_version"], "source_run_id":bundle["source_run_id"],
                   "scope":"DEMO_HEDGING_PROPOSAL_NOT_BANK_ORDER", "proposal":request["proposal"]}
        approved = decision == "APPROVE"
        result = dict(schema_version="2.0", case_id=request["case_id"], review_id="twreview-"+request_hash,
                      proposal_id=request["proposal"]["proposal_id"],proposal_version=request["proposal"]["version"],
                      decision=decision, evaluated_at=now, valid_until=bundle["valid_until"], review_attempt=attempt,
                      policy_version=bundle["policy_version"], proposal_hash=digest(request["proposal"]),
                      export_allowed=approved, execution_allowed=False,
                      authorization_scope="DEMO_PROPOSAL_FILE_ONLY", evidence_level="SELF_ATTESTED_DEMO",
                      approved_payload_sha256=digest(payload) if approved else None,
                      export_payload=payload if approved else None, metrics=metrics, checks=checks,
                      regulatory_obligations=policy["regulatory_obligations"], next_action=next_action(decision))
        validate("tw_phase2_output", result)
        self.store.save_review(request_hash, request, result)
        return result

    def export_file(self, review_id, destination):
        """從已保存的審查取得核准內容，再檢查期限／政策／雜湊後寫入新 JSON。

        輸入為 review_id 及本地目的路徑；輸出為路徑、檔案 SHA-256 與交易禁止標記。
        不接受呼叫者另傳 payload，避免審查 A 卻匯出 B；錯誤會拋出例外並阻擋寫檔。
        此方法沒有服務認證或跨程序權限控制；其他程式自行寫檔並不會被它攔截。
        有效許可也非一次性票券：不可覆寫同檔，但可在期限內匯出到不同新路徑。
        """
        if not review_id.startswith("twreview-"):
            raise ValueError("不是 v2 review_id")
        row = self.store.review_by_hash(review_id.removeprefix("twreview-"))
        if row is None:
            raise ValueError("找不到已保存審查")
        request, result = row
        saved = self.store.case(request["case_id"])
        if not saved or result["decision"] != "APPROVE" or not result["export_allowed"]:
            raise ValueError("沒有匯出許可")
        _, context, bundle = saved
        if parse_time(self.now()) > parse_time(result["valid_until"]) or digest(self.policy) != bundle["policy_hash"]:
            raise ValueError("許可已過期或政策已變更，請重新審查")
        if context_checks(context, self.policy, self.now()):
            raise ValueError("匯出時資料／政策已失效")
        if self.store.reviews(request["case_id"])[-1][2]["review_id"] != review_id:
            raise ValueError("僅可使用此案件最新審查")
        # 與 digest 使用同一序列化口徑；雜湊用於內容比對，不是簽章或身分認證。
        raw = json.dumps(result["export_payload"], sort_keys=True, separators=(",", ":"),ensure_ascii=False,allow_nan=False).encode("utf-8")
        from hashlib import sha256
        if sha256(raw).hexdigest() != result["approved_payload_sha256"]:
            raise ValueError("核准內容雜湊不一致")
        target = Path(destination)
        if target.suffix.lower() != ".json":
            raise ValueError("此版只允許 JSON 方案檔案")
        target.parent.mkdir(parents=True, exist_ok=True)
        # 不覆寫既有檔案；匯出的是方案，不是銀行指令，也不會呼叫交易 API。
        with target.open("xb") as stream:
            stream.write(raw)
        return {"path":str(target.resolve()),"sha256":result["approved_payload_sha256"],"execution_allowed":False}
