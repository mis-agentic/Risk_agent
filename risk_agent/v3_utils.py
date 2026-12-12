"""v3 共用工具：固定序列化、資料綁定，以及只允許寫入 Risk 專案的路徑。"""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

from .contracts import ROOT, digest, parse_time


def canonical_bytes(value):
    """產生雜湊與交換檔案共同採用的 UTF-8 bytes；拒絕 NaN／Infinity。"""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def risk_path(path):
    """解析路徑並限制在 Risk_agent 內，包含符號連結解析後的實際位置。"""
    target = Path(path)
    if not target.is_absolute():
        target = ROOT / target
    target = target.resolve()
    if not target.is_relative_to(ROOT.resolve()):
        raise ValueError("輸出與設定路徑必須位於 Risk_agent 內")
    return target


def utc_now():
    """取得含時區的 UTC 時間，供正式時鐘或測試替換。"""
    return datetime.now(timezone.utc)


def stamp(value):
    """輸出明確含時區的 ISO 時間。"""
    if value.tzinfo is None:
        raise ValueError("時鐘必須包含時區")
    return value.isoformat().replace("+00:00", "Z")


def context_hash(request):
    """只綁定計算依據，不含提案、回報metrics或本身，讓同案能升版重算。"""
    return digest({key: request[key] for key in (
        "erp_context", "market", "inventory", "company_profile_hash", "policy_hash"
    )})


def package_hash(package):
    """發布包排除自身 policy_hash 後計算，避免自我引用。"""
    body = deepcopy(package)
    body.pop("policy_hash", None)
    return digest(body)


def write_new_json(path, value):
    """只在 Risk 內建立新 JSON；既有檔案內容相同則冪等接受，不覆寫其他內容。"""
    path = risk_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = canonical_bytes(value)
    try:
        with path.open("xb") as stream:
            stream.write(raw)
    except FileExistsError:
        if path.read_bytes() != raw:
            raise ValueError("既有檔案內容不同，禁止覆寫")
    return path


def active_until(package, request):
    """以政策／ERP／市場／庫存中最早到期的時間限制核准有效期。"""
    from datetime import timedelta
    freshness = package["freshness"]
    return min(
        parse_time(package["valid_until"]),
        parse_time(request["erp_context"]["report"]["generated_at"]) + timedelta(seconds=freshness["erp_generated_max_age_seconds"]),
        parse_time(request["market"]["as_of"]) + timedelta(seconds=freshness["market_max_age_seconds"]),
        parse_time(request["inventory"]["as_of"]) + timedelta(seconds=freshness["inventory_max_age_seconds"]),
    )

