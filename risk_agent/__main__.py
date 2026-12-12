"""命令列轉接層：讀 JSON → 建立控制器 → 呼叫方法 → 將結果印到 stdout。

這不是常駐 HTTP/MCP/A2A 服務；每個指令是一個獨立程序。
跨程序要使用同一 --db 才能找到 prepare／review 保存的案件與許可。
"""
import argparse
from copy import deepcopy
from datetime import timedelta
import json
import sys
from pathlib import Path
from uuid import uuid4

from .agent import RiskAgent
from .contracts import ROOT, parse_time, read_json, write_json
from .ingestion import fetch_source
from .storage import Store
from .taiwan_agent import TaiwanRiskAgent
from .tw_demo import run_demo


def legacy_demo():
    """執行固定時間的模擬流程：準備限制、退回超限提案、修正後審查。
    
    每次新增案件 ID，輸出 JSON 至 artifacts/demo 並保存 SQLite 歷史。
    回傳執行摘要；示範數字與時間不代表即時資料或真實 NVIDIA 交易。"""
    directory = ROOT / "artifacts" / "demo"
    directory.mkdir(parents=True, exist_ok=True)
    store = Store(directory / "risk.sqlite")
    request = read_json(ROOT / "examples" / "phase1_input.json")
    request["case_id"] += "-" + uuid4().hex[:8]
    clock = parse_time(request["as_of"]) + timedelta(seconds=60)
    agent = RiskAgent(store, read_json(ROOT / "examples" / "demo_policy.json"), clock=lambda: clock)
    bundle = agent.prepare(request)
    review = read_json(ROOT / "examples" / "phase2_input.json")
    review.update(case_id=request["case_id"], constraint_bundle_id=bundle["constraint_bundle_id"], context_hash=bundle["context_hash"])
    for name, value in [("phase1_input", request), ("phase1_output", bundle), ("phase2_input", review)]:
        write_json(directory / f"{name}.json", value)
    rejected = agent.review(review)
    write_json(directory / "phase2_revise.json", rejected)
    # 深拷貝保留第一版內容，避免修改巢狀 legs 時連帶改掉原提案。
    corrected = deepcopy(review)
    corrected["proposal"]["version"] = 2
    corrected["proposal"]["legs"][0]["notional"] = 1500000
    approved = agent.review(corrected)
    write_json(directory / "phase2_corrected_input.json", corrected)
    write_json(directory / "phase2_output.json", approved)
    store.close()
    return {"output_directory": str(directory), "prepare": bundle["status"], "first_review": rejected["decision"], "second_review": approved["decision"], "execution_allowed": approved["execution_allowed"], "clock": "Frozen demo clock; not a live quote"}


def main():
    """優先派送v3規範發布／送審／demo，並保留臺灣v2與美國v1命令。
    
    讀取輸入與政策後呼叫對應控制器，最後將結果印成 JSON。
    美國 v1 須顯式選擇 legacy；--at 僅供模擬凍結時鐘，不能作實盤授權。
    非 demo 分支使用 finally 確保關閉資料庫。"""
    from .v3_cli import COMMANDS, main as v3_main
    if len(sys.argv) > 1 and sys.argv[1] in COMMANDS:
        return v3_main()
    parser = argparse.ArgumentParser(description="Risk v3: publish-rules -> review-and-dispatch -> tests; legacy v2 commands retained")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in sorted(COMMANDS):
        commands.add_parser(name, add_help=False, help="v3 entry (use this command --help for options)")
    commands.add_parser("v2-demo")
    commands.add_parser("legacy-demo")
    for command in ("prepare", "review"):
        sub = commands.add_parser(command)
        sub.add_argument("--input", required=True)
        sub.add_argument("--db", default="artifacts/risk.sqlite")
        sub.add_argument("--policy", help="Default: config/tw_policy.json; --legacy-v1 uses old demo policy")
        sub.add_argument("--legacy-v1", action="store_true", help="Explicitly opt into archived US v1 contracts")
        sub.add_argument("--at", help="Optional frozen evaluation clock for DEMO requests only")
    export = commands.add_parser("export")
    export.add_argument("--review-id", required=True)
    export.add_argument("--output", required=True)
    export.add_argument("--db", default="artifacts/risk.sqlite")
    export.add_argument("--policy", default=str(ROOT/"config/tw_policy.json"))
    export.add_argument("--at", help="Frozen clock for demo proposal export only")
    fetch = commands.add_parser("fetch")
    fetch.add_argument("source_id")
    fetch.add_argument("--user-agent", required=True)
    fetch.add_argument("--db", default="artifacts/risk.sqlite")
    fetch.add_argument("--output", default="artifacts/sources")
    args = parser.parse_args()
    if args.command == "v2-demo":
        result = run_demo()
    elif args.command == "legacy-demo":
        result = legacy_demo()
    else:
        # prepare、review、export 分次執行時，SQLite 是延續案件記憶的共同依據。
        store = Store(args.db)
        try:
            if args.command == "fetch":
                result = fetch_source(args.source_id, args.user_agent, args.output, store)
            elif args.command == "export":
                # export 不接受 --input：內容只能由已保存的核准結果取得。
                agent = TaiwanRiskAgent(store, read_json(args.policy), clock=(lambda:parse_time(args.at)) if args.at else None)
                result = agent.export_file(args.review_id,args.output)
            else:
                request = read_json(args.input)
                if args.at:
                    context = request if args.command == "prepare" else (store.case(request["case_id"]) or [None, {}])[1]
                    if context.get("mode") != "DEMO":
                        raise ValueError("--at 僅供 DEMO 使用")
                # v2 是預設主線；舊 RiskAgent 類別仍為美國 v1，不可誤用名稱混接。
                controller = RiskAgent if args.legacy_v1 else TaiwanRiskAgent
                policy_path = args.policy or str(ROOT/("examples/demo_policy.json" if args.legacy_v1 else "config/tw_policy.json"))
                agent = controller(store, read_json(policy_path), clock=(lambda: parse_time(args.at)) if args.at else None)
                result = getattr(agent, args.command)(request)
        finally:
            store.close()
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
