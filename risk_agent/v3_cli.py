"""共同入口：AI與零token模式共用本地記憶、輸入格式、檢查與送測；服務整合均為選用。"""
import argparse
import json
import os
import sys

from .contracts import ROOT, parse_time, read_json
from .erp_client import FixtureERPVerifier
from .test_delivery import TestDelivery
from .v3_demo import run_demo
from .v3_sources import capture_source, revise_catalog
from .v3_utils import risk_path, write_new_json

COMMANDS = {"publish-rules", "review-and-dispatch", "serve-mcp", "demo", "v3-demo", "capture-source", "revise-rule", "replace-rule-source"}


def main(argv=None):
    """預設只需OpenAI；--mode offline完全不呼叫模型，--mode demo為相容別名。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env", override=False)
    except ImportError:
        pass
    parser = argparse.ArgumentParser(description="Risk: AI or zero-token -> same hard checks -> same output")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--mode", choices=["ai", "offline", "demo"], default=os.getenv("RISK_MODE", "ai"))
    parser.add_argument("--session-id", default="treasury-risk")
    parser.add_argument("--db", help="Optional local SQLite path; default is shared artifacts/risk/risk.sqlite")
    parser.add_argument("--policy", default="config/v3_internal_policy.json")
    parser.add_argument("--profile", default="config/agent_company_profile.json")
    parser.add_argument("--external", default="config/v3_external_rules.json")
    parser.add_argument("--input")
    parser.add_argument("--output")
    parser.add_argument("--at", help="Optional shared DEMO clock for both reasoning modes")
    parser.add_argument("--erp-mode", choices=["input", "rest", "mcp", "fixture"], default=None)
    parser.add_argument("--reuse-policy", help="Offline publish can reuse a previously compiled policy, including AI output")
    parser.add_argument("--mas-repo")
    parser.add_argument("--source-id")
    parser.add_argument("--url")
    parser.add_argument("--rule-id")
    parser.add_argument("--editor")
    parser.add_argument("--reason")
    parser.add_argument("--new-version")
    args = parser.parse_args(argv)
    clock = (lambda: parse_time(args.at)) if args.at else None
    if args.command == "serve-mcp":
        try:
            import uvicorn
            from .ai_settings import AISettings
            from .mcp_server import create_app
            settings = AISettings.load()
            uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.mcp_port)
            return
        except (ImportError, ValueError) as exc:
            result = {"runtime_mode": "AI", "status": "UNAVAILABLE", "message": str(exc), "fallback_used": False}
    elif args.command in {"publish-rules", "review-and-dispatch"}:
        if args.command == "review-and-dispatch" and not args.input:
            parser.error("review-and-dispatch需要--input")
        if args.reuse_policy and (args.mode == "ai" or args.command != "publish-rules"):
            parser.error("--reuse-policy只用於離線發布")
        label = "AI" if args.mode == "ai" else "OFFLINE"
        try:
            from .ai_settings import AISettings, AgentUnavailable
            settings = AISettings.load()
            if args.db:
                settings.database_url = "sqlite:///" + risk_path(args.db).as_posix()
            if args.erp_mode:
                settings.require_erp_mcp = False
                settings.erp_source = "input" if args.erp_mode == "fixture" else args.erp_mode
            phase = "publish" if args.command == "publish-rules" else "review"
            request = read_json(risk_path(args.input)) if args.input else None
            delivery = TestDelivery(mas_repo=args.mas_repo, clock=clock)
            verifier = FixtureERPVerifier() if args.erp_mode == "fixture" else None
            if args.mode == "ai":
                import asyncio
                from .ai_runtime import AIWorkflow
                settings.validate(phase)
                workflow = AIWorkflow(settings, clock=clock, delivery=delivery, erp_verifier=verifier)
                result = asyncio.run(workflow.run(phase, request, args.session_id))
            else:
                if args.erp_mode in {"rest", "mcp"}:
                    parser.error("離線測試只用本地輸入；外部服務保留在選用AI整合入口")
                from .offline_runtime import OfflineWorkflow
                workflow = OfflineWorkflow(settings, clock=clock, delivery=delivery, erp_verifier=verifier,
                                           policy_path=args.policy, profile_path=args.profile, external_path=args.external)
                result = workflow.run(phase, request, reuse_policy=args.reuse_policy)
        except ImportError:
            result = {"runtime_mode": label, "status": "UNAVAILABLE", "message": "請安裝requirements-dev；AI另裝requirements-agent", "fallback_used": False}
        except AgentUnavailable as exc:
            result = {"runtime_mode": label, "status": "UNAVAILABLE", "message": str(exc), "fallback_used": False}
        except Exception as exc:
            result = {"runtime_mode": label, "status": "ERROR", "error_type": type(exc).__name__, "fallback_used": False}
    elif args.command in {"demo", "v3-demo"}:
        result = run_demo(args.mas_repo)
    elif args.command == "capture-source":
        if not args.source_id or not args.url:
            parser.error("capture-source需要--source-id與--url")
        result = capture_source(args.source_id, args.url, args.output or "data/regulatory_sources")
    elif args.command in {"revise-rule", "replace-rule-source"}:
        if not all((args.input, args.output, args.rule_id, args.editor, args.reason, args.new_version)):
            parser.error("revise-rule需要input/output/rule-id/editor/reason/new-version")
        result = revise_catalog(args.external, args.rule_id, read_json(risk_path(args.input)),
                                args.editor, args.reason, args.new_version, args.output,
                                allow_source_update=args.command == "replace-rule-source")
    else:
        parser.error("未知指令")
    result.setdefault("execution_allowed", False)
    if args.output and args.command not in {"capture-source", "revise-rule", "replace-rule-source"}:
        write_new_json(args.output, result.get("policy_package", result))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if result.get("status") in {"UNAVAILABLE", "ERROR"}:
        raise SystemExit(2)
    return result

