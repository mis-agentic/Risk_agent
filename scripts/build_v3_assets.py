"""生成v3契約與模擬設定；只寫Risk_agent，保留v1/v2資產。重建會覆寫v3產物。"""
from copy import deepcopy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://risk-agent.local/schemas/"
MONEY = {"type": "string", "pattern": r"^-?[0-9]{1,16}\.[0-9]{4}$"}
POS_MONEY = {"type": "string", "pattern": r"^(?!0+\.0{4}$)[0-9]{1,16}\.[0-9]{4}$"}
PRICE = {"type": "string", "pattern": r"^(?!0+(?:\.0+)?$)[0-9]{1,16}(?:\.[0-9]{1,8})?$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 500}
ID = {"type": "string", "pattern": r"^[A-Za-z0-9][A-Za-z0-9_-]{0,100}$"}
HASH = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
TIME = {"type": "string", "format": "date-time"}
PERIOD = {"type": "string", "pattern": r"^[0-9]{4}-(0[1-9]|1[0-2])$"}


def obj(properties, required=None, extra=False):
    """產生預設禁止未知欄位的物件格式。"""
    return {"type": "object", "properties": properties, "required": list(properties) if required is None else required, "additionalProperties": extra}


def ref(name):
    """產生由本地registry解析的Schema參照，不需網路查詢。"""
    return {"$ref": BASE + name + ".json"}


def save(name, value):
    """將可重建資產寫進Risk專案內。"""
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def schema(name, body):
    """加上全域唯一ID，避免v1/v2的registry參照混用。"""
    value = {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": BASE + name + ".json", **body}
    save("schemas/" + name + ".json", value)


def generate_schemas():
    """建立三段交換、共用欄位、核准包、manifest及送測收據格式。"""
    erp_path = ROOT / "schemas/v3_erp_report.json"
    upstream = ROOT.parent / "Erp_agent/docs/schemas/exposure-report-v1.schema.json"
    erp = json.loads((upstream if upstream.exists() else erp_path).read_text(encoding="utf-8"))
    schema("v3_erp_report", erp)
    leg = obj({
        "trade_id": ID, "exposure_key": TEXT, "product": {"const": "deliverable_forward"},
        "currency": {"enum": ["USD", "EUR", "JPY"]}, "period": PERIOD,
        "direction": {"enum": ["BUY_FOREIGN", "SELL_FOREIGN"]}, "notional": POS_MONEY,
        "forward_rate_twd": PRICE, "fee_twd": {"type": "string", "pattern": r"^[0-9]{1,16}\.[0-9]{4}$"},
        "counterparty_id": ID,
    })
    fee_schedule = obj({
        "schedule_id": ID, "mode": {"const": "RISK_FIXED_DEMO"}, "currency": {"const": "TWD"},
        "calculation": {"const": "PER_CONTRACT"}, "applies_to": {"const": ["EXISTING", "NEW"]},
        "effective_from": TIME, "effective_to": TIME,
        "source": obj({"kind": {"const": "INTERNAL_SIMULATION"}, "reference": TEXT,
                       "is_bank_quote": {"const": False}, "rationale": TEXT}),
        "entries": {"type": "array", "minItems": 2, "items": obj({
            "counterparty_id": ID, "product": {"const": "deliverable_forward"},
            "fee_twd": {"type": "string", "pattern": r"^[0-9]{1,16}\.[0-9]{4}$"}})},
    })
    notional_aggregation = {"const": {"group_by": ["exposure_key", "counterparty_id"],
                            "include_existing": True, "include_proposed": True,
                            "limit_parameter": "max_single_contract_ratio", "unit": "TWD"}}
    actor = obj({"actor_id": ID, "department": TEXT})
    evidence = obj({
        **{k: {"type": ["string", "null"], "minLength": 1} for k in (
            "policy_approval_ref", "procedure_ref", "liquidity_review_ref", "reporting_plan_ref",
            "register_ref", "valuation_schedule_ref", "supervision_ref", "audit_plan_ref")},
        "hedging_reviews_per_month": {"type": "integer", "minimum": 0},
        "personnel": obj({role: actor for role in ("trader", "confirmer", "settler", "risk_reviewer")}),
    })
    source_label = obj({"kind": {"enum": ["SYNTHETIC_DEMO", "ERP_LEDGER", "BANK_QUOTE"]}, "reference": TEXT})
    market = obj({
        "snapshot_id": ID, "as_of": TIME, "quote_convention": {"const": "TWD_PER_FOREIGN"}, "source": source_label,
        "quotes": {"type": "array", "maxItems": 3, "items": obj({
            "currency": {"enum": ["USD", "EUR", "JPY"]}, "spot_twd": PRICE,
            "forward_rates": {"type": "array", "maxItems": 6, "items": obj({"period": PERIOD, "rate_twd": PRICE})},
        })},
    })
    inventory = obj({
        "as_of": TIME, "completeness": {"enum": ["CONFIRMED_COMPLETE", "UNKNOWN"]},
        "cash_scope": {"const": "EXCLUDED"}, "source": source_label,
        "existing_hedges": {"type": "array", "maxItems": 500, "items": leg},
    })
    erp_request = obj({
        "entity_ids": {"type": "array", "minItems": 1, "maxItems": 1, "items": ID},
        "as_of_date": {"type": "string", "format": "date"}, "horizon_months": {"const": 6},
        "currencies": {"type": "null"}, "include_overdue_summary": {"const": True},
        "scenario": {"enum": ["baseline", "fixture_only"]},
    })
    proposal = obj({
        "proposal_id": ID, "version": {"type": "integer", "minimum": 1},
        "solve_status": {"enum": ["OPTIMAL", "FEASIBLE", "INFEASIBLE", "NO_ACTION"]},
        "market_snapshot_id": ID, "legs": {"type": "array", "maxItems": 500, "items": leg},
        "conflict_rule_ids": {"type": "array", "items": TEXT, "uniqueItems": True},
    })
    common_defs = {"leg": leg, "evidence": evidence, "market": market, "inventory": inventory,
                   "erp_request": erp_request, "proposal": proposal}
    schema("v3_common", {"$defs": common_defs})
    review = obj({
        "contract_version": {"const": "3.0"}, "case_id": ID, "policy_bundle_id": ID,
        "policy_hash": HASH, "company_profile_hash": HASH,
        "erp_context": obj({"request": erp_request, "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128, "pattern": r"^[A-Za-z0-9_.:-]+$"}, "report": ref("v3_erp_report")}),
        "market": market, "inventory": inventory, "proposal": proposal, "governance_evidence": evidence,
        "context_hash": HASH, "calculated_metrics": {"type": "object"},
    }, required=["contract_version", "case_id", "policy_bundle_id", "policy_hash", "company_profile_hash",
                 "erp_context", "market", "inventory", "proposal", "governance_evidence", "context_hash"])
    schema("v3_review_request", review)
    check = obj({
        "rule_id": TEXT, "status": {"enum": ["PASS", "FAIL", "DEFERRED"]}, "category": TEXT, "message": TEXT,
        "field": {"type": ["string", "null"]}, "actual": {}, "limit": {}, "difference": {},
        "required_action": TEXT, "sources": {"type": "array", "items": {"type": "object"}},
        "rationale": {"type": ["string", "null"]},
    })
    schema("v3_review_result", obj({
        "contract_version": {"const": "3.0"}, "case_id": TEXT, "review_id": ID,
        "decision": {"enum": ["APPROVE", "REJECT"]}, "proposal_id": TEXT, "proposal_version": {"type": "integer"},
        "policy_bundle_id": TEXT, "policy_hash": {"type": ["string", "null"]},
        "context_hash": {"type": ["string", "null"]}, "evaluated_at": TIME,
        "valid_until": {"type": ["string", "null"], "format": "date-time"},
        "review_attempt": {"type": "integer", "minimum": 0}, "checks": {"type": "array", "items": check},
        "metrics": {"type": ["object", "null"]}, "required_action": TEXT,
        "authorization_scope": {"const": "DEMO_PROPOSAL_TEST_ONLY"}, "execution_allowed": {"const": False},
        "erp_verification": {"type": ["object", "null"]},
    }))
    # 規範包保留詳細公式與來源欄位；內容語意由publisher核對允許的規則及設定。
    schema("v3_policy_package", obj({
        "contract_version": {"const": "3.0"}, "status": {"const": "READY"},
        "policy_bundle_id": ID, "policy_version": TEXT, "policy_hash": HASH, "company_profile_hash": HASH,
        "issued_at": TIME, "valid_until": TIME, "scope": {"type": "object"}, "company_profile": {"type": "object"},
        "erp_request_template": {"type": "object"}, "erp_contract": {"type": "object"},
        "required_erp_fields": {"type": "array", "items": TEXT}, "variable_bindings": {"type": "array"},
        "derived_variables": {"type": "array"}, "evaluation_contract": {"type": "object"},
        "external_rules": {"type": "array", "minItems": 1, "items": {"type": "object"}},
        "internal_rules": {"type": "array", "minItems": 1, "items": {"type": "object"}},
        "limits": {"type": "object"}, "calibration": {"type": "object"},
        "market_requirements": {"type": "object"}, "inventory_requirements": {"type": "object"},
        "proposal_contract": obj({"allowed_counterparties": {"type": "array", "minItems": 2, "items": ID},
                                   "notional_aggregation": notional_aggregation,
                                   "fee_schedule": fee_schedule}, extra=True),
        "delivery_contract": {"type": "object"},
        "legal_coverage": {"type": "object"}, "source_import_policy": {"type": "object"},
        "freshness": {"type": "object"}, "hash_contract": {"type": "object"},
    }))
    schema("v3_approved_test_bundle", obj({
        "contract_version": {"const": "3.0"}, "scope": {"const": "DEMO_PROPOSAL_TEST_ONLY"},
        "execution_allowed": {"const": False}, "review": ref("v3_review_result"),
        "policy_package": ref("v3_policy_package"), "review_request": ref("v3_review_request"),
        "source_run_id": {"type": "string", "format": "uuid"}, "proposal_hash": HASH,
        "legal_coverage": {"type": "object"}, "erp_verification": {"type": "object"},
    }))
    schema("v3_manifest", obj({
        "contract_version": {"const": "3.0"}, "case_id": ID, "review_id": ID, "payload_file": {"const": "approved_payload.json"},
        "approved_payload_sha256": HASH, "valid_until": TIME, "execution_allowed": {"const": False},
    }))
    schema("v3_test_receipt", obj({
        "contract_version": {"const": "3.0"}, "review_id": TEXT, "status": {"enum": ["PASSED", "FAILED"]},
        "reason": TEXT, "manifest_path": TEXT, "approved_payload_sha256": {"type": ["string", "null"]},
        "started_at": TIME, "finished_at": TIME, "exit_code": {"type": ["integer", "null"]},
        "collected": {"type": "integer"}, "executed": {"type": "integer"}, "skipped": {"type": "integer"},
        "handoff_received": {"type": "boolean"}, "evidence_path": {"type": ["string", "null"]},
        "report_path": {"type": ["string", "null"]}, "execution_allowed": {"const": False},
    }))


def generate_config():
    """由設計草案建立實作設定；官方快照須先實際下載，不會捏造來源雜湊。"""
    draft = json.loads((ROOT / "examples/v3/policy_package.draft.json").read_text(encoding="utf-8"))
    save("config/v3_contract_template.json", draft)
    captures = json.loads((ROOT / "data/regulatory_sources/catalog_capture.json").read_text(encoding="utf-8"))
    rules = deepcopy(draft["external_rules"])
    for rule in rules:
        num = "19" if "_19_" in rule["rule_id"] else "20" if "_20_" in rule["rule_id"] else "21"
        key = "cbc_order" if "CBC" in rule["rule_id"] else "fsc_" + num
        capture = captures[key]
        original = rule["source"]
        rule["source"] = {
            **original, **capture, "canonical_law_url": original["source_url"],
            "effective_from": None, "effective_date_status": "NOT_VERIFIED_FOR_LIVE",
            "review_status": "VERIFIED_REFERENCE_DEMO",
            "reviewed_by": "implementation_reference_check",
            "reviewed_at": capture["retrieved_at"],
            "human_company_approval": False,
        }
        if key == "cbc_order":
            rule["source"]["source_kind"] = "OFFICIAL_SUPPLEMENT_TO_LAW"
            rule["source"]["snapshot_document_title"] = "央行2024-10-30調高年度結匯額度官方說明"
            rule["source"]["coverage_note"] = "快照是後續公告；原申報辦法全文URL另列，未宣稱已下載該全文。"
        if "_21_22_" in rule["rule_id"]:
            rule["supporting_sources"] = [{**rule["source"], **captures["fsc_22"], "article": "22",
                                           "review_status": "VERIFIED_REFERENCE_DEMO"}]
    save("config/v3_external_rules.json", {
        "version": "TW-REFERENCE-2026-12-v3", "mode": "DEMO",
        "verification": "Reference text checked for educational scope; no real company legal approval",
        "rules": rules, "revision_history": [],
    })
    evidence = json.loads((ROOT / "examples/tw/governance_evidence.json").read_text(encoding="utf-8"))
    evidence.update(supervision_ref="DEMO-supervision", audit_plan_ref="DEMO-audit")
    profile = {**draft["scope"], "name": "Aster Electronics 模擬臺灣公司", "governance_evidence": evidence}
    save("config/v3_company_profile.json", profile)
    save("config/v3_internal_policy.json", {
        "version": "TW-DEMO-2026-12-v3-r1", "status": "APPROVED_DEMO",
        "effective_from": "2026-12-01T00:00:00+08:00", "effective_to": "2027-12-01T00:00:00+08:00",
        "package_ttl_seconds": 86400, "max_review_attempts": 3,
        "rules": draft["internal_rules"], "calibration": draft["calibration"],
        "fee_schedule": draft["proposal_contract"]["fee_schedule"],
        "freshness": draft["freshness"], "approved_counterparties": draft["proposal_contract"]["allowed_counterparties"],
        "limits": {"max_hedge_ratio": "0.80", "base_currency_residual": "0.50", "concentration_penalty": "0.20",
                   "max_total_residual_ratio": "0.40", "max_single_contract_ratio": "0.30",
                   "max_counterparty_share": "0.60", "max_fee_ratio": "0.01",
                   "max_stress_loss_ratio": "0.05", "max_contract_loss_ratio": "0.04",
                   "max_derivative_loss_ratio": "0.12", "spot_shocks": ["-0.10", "0.10"]},
    })


if __name__ == "__main__":
    generate_schemas()
    generate_config()

