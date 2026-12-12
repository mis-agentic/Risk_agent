"""Risk內的pytest插件：保存實際收集／執行／跳過數，避免全skip被當作送測成功。"""
import json
import os
from .v3_utils import risk_path

_COUNTS = {"collected": 0, "executed": 0, "skipped": 0, "failed": 0}


def pytest_collection_finish(session):
    """保存實際收集數，明確指定的Risk交接測試也須被收集。"""
    _COUNTS["collected"] = len(session.items)


def pytest_runtest_logreport(report):
    """以call階段記錄已執行測試，setup跳過與失敗另計。"""
    if report.when == "call" and not report.skipped:
        _COUNTS["executed"] += 1
    if report.skipped:
        _COUNTS["skipped"] += 1
    if report.failed:
        _COUNTS["failed"] += 1


def pytest_sessionfinish(session, exitstatus):
    """將統計寫入Risk指定位置；不在mas-e2e-tests留下測試產物。"""
    path = risk_path(os.environ["RISK_PYTEST_COUNTS"])
    path.write_text(json.dumps({**_COUNTS, "exit_code": int(exitstatus)}), encoding="utf-8")

