"""Risk的送測轉接器：產物只在Risk內，外部測試repo只讀，沒有接收證據就不能報成功。"""
import os
from pathlib import Path
import subprocess
import sys

from .contracts import ROOT, read_json
from .v3_utils import risk_path, stamp, utc_now, write_new_json


class TestDelivery:
    """在mas-e2e-tests環境執行既有ERP契約測試及Risk擁有的讀取／重算測試。"""

    __test__ = False

    def __init__(self, mas_repo=None, python=None, timeout=60, clock=None):
        """測試repo為可信部署設定，不能由方案輸入指定。"""
        self.mas_repo = Path(mas_repo or ROOT.parent / "mas-e2e-tests").resolve()
        self.python = str(python or sys.executable)
        self.timeout = timeout
        self.clock = clock or utc_now

    def failure(self, review_id, reason, evaluated_at, manifest_path="NOT_CREATED", checksum=None):
        """建立不具執行許可的失敗收據，供匯出／環境／測試各種錯誤共用。"""
        return {"contract_version": "3.0", "review_id": review_id, "status": "FAILED",
                "reason": reason[:450] or "TEST_DELIVERY_FAILED", "manifest_path": str(manifest_path),
                "approved_payload_sha256": checksum, "started_at": evaluated_at, "finished_at": stamp(self.clock()),
                "exit_code": None, "collected": 0, "executed": 0, "skipped": 0, "handoff_received": False,
                "evidence_path": None, "report_path": None, "execution_allowed": False}

    def dispatch(self, manifest_path, evaluated_at):
        """讀取Risk產物，啟動pytest並查驗本次回執；測試失敗不修改原核准payload。"""
        manifest_path = risk_path(manifest_path)
        manifest = read_json(manifest_path)
        receipt = self.failure(manifest["review_id"], "TEST_DELIVERY_FAILED", evaluated_at,
                               str(manifest_path), manifest["approved_payload_sha256"])
        directory = manifest_path.parent
        ack = directory / "handoff_ack.json"
        counts = directory / "pytest_counts.json"
        report = directory / "junit.xml"
        config = self.mas_repo / "pyproject.toml"
        erp_test = self.mas_repo / "tests/contract/test_erp_contract.py"
        adapter = ROOT / "integration/mas_e2e/test_risk_handoff.py"
        if not config.is_file() or not erp_test.is_file() or not adapter.is_file():
            receipt["reason"] = "找不到測試repo、ERP契約測試或Risk讀取器"
            write_new_json(directory / "test_receipt.json", receipt)
            return receipt
        # 防止先前產物充當本次接收證據；目錄由review_id唯一化，重送由DB收據處理。
        if counts.exists() or ack.exists():
            receipt["reason"] = "送測目錄已有執行證據，拒絕重新使用"
            return receipt
        env = {**os.environ,
               "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
               "PYTHONPATH": os.pathsep.join((str(ROOT), str(self.mas_repo))),
               "RISK_APPROVED_MANIFEST": str(manifest_path), "RISK_HANDOFF_ACK": str(ack),
               "RISK_PYTEST_COUNTS": str(counts), "RISK_EVALUATED_AT": evaluated_at,
               "TMP": str(ROOT / "artifacts/tmp"), "TEMP": str(ROOT / "artifacts/tmp")}
        # 不讓pytest處理外部PYTEST_ADDOPTS而意外收集其他程式；環境中的ERP credentials不印出。
        env.pop("PYTEST_ADDOPTS", None)
        risk_path("artifacts/tmp").mkdir(parents=True, exist_ok=True)
        command = [self.python, "-B", "-m", "pytest", "-c", str(config), "--rootdir", str(self.mas_repo),
                   "--import-mode=importlib", "-p", "no:cacheprovider", "-p", "risk_agent.pytest_handoff",
                   "--basetemp", str(directory / "pytest_tmp"), "--junitxml", str(report),
                   str(erp_test), str(adapter), "-q"]
        try:
            run = subprocess.run(command, cwd=self.mas_repo, env=env, capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=self.timeout)
            (directory / "pytest.log").write_text(run.stdout + "\n" + run.stderr, encoding="utf-8")
            receipt["exit_code"] = run.returncode
            values = read_json(counts) if counts.is_file() else {}
            for key in ("collected", "executed", "skipped"):
                receipt[key] = values.get(key, 0)
            received = read_json(ack) if ack.is_file() else {}
            receipt["handoff_received"] = received.get("received_and_recomputed") is True and received.get("review_id") == manifest["review_id"] and received.get("approved_payload_sha256") == manifest["approved_payload_sha256"]
            ok = run.returncode == 0 and receipt["executed"] > 0 and receipt["handoff_received"] and values.get("exit_code") == 0
            receipt["status"] = "PASSED" if ok else "FAILED"
            receipt["reason"] = "本次核准資料已接收並重算，ERP契約測試完成" if ok else "測試失敗、全skip或缺少本次接收證據"
            receipt["evidence_path"] = str(ack) if ack.exists() else None
            receipt["report_path"] = str(report) if report.exists() else None
        except (OSError, subprocess.TimeoutExpired):
            receipt["reason"] = "測試程序無法啟動或逾時"
        receipt["finished_at"] = stamp(self.clock())
        write_new_json(directory / "test_receipt.json", receipt)
        return receipt

