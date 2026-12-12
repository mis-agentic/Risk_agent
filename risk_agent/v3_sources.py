"""官方來源擷取及修訂紀錄。下載不會自動讓規則生效；原始 bytes 保留供比對。"""
from datetime import datetime, timezone
from hashlib import sha256
import json
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .contracts import read_json
from .v3_utils import risk_path, stamp, write_new_json

ALLOWED_HOSTS = {
    "law.fsc.gov.tw", "law.moj.gov.tw", "twse-regulation.twse.com.tw",
    "www.cbc.gov.tw", "www.law.cbc.gov.tw", "law-out.mof.gov.tw",
}


class OfficialRedirect(HTTPRedirectHandler):
    """重新導向仍限官方 HTTPS 網站，避免下載入口被轉往未知站點。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """驗證新網址後才交由標準 urllib 處理。"""
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_url(url):
    """只接受允許名單中的 HTTPS 官方來源；不接受網址內的帳號密碼。"""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS or parsed.username or parsed.password:
        raise ValueError("法規來源必須是允許清單內的官方 HTTPS 網址")


def capture_source(source_id, url, output="data/regulatory_sources", now=None):
    """下載最多4MB原始文件及來源metadata，初始狀態一律UNVERIFIED。"""
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", source_id):
        raise ValueError("來源ID格式錯誤")
    validate_url(url)
    directory = risk_path(output)
    request = Request(url, headers={"User-Agent": "RiskAgent-Educational-Reference/3.0"})
    with build_opener(OfficialRedirect()).open(request, timeout=20) as response:
        raw = response.read(4 * 1024 * 1024 + 1)
        fetched_url = response.url
        content_type = response.headers.get("Content-Type", "")
    if not raw or len(raw) > 4 * 1024 * 1024:
        raise ValueError("來源為空或超過4MB")
    checksum = sha256(raw).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (source_id + "-" + checksum[:16] + ".raw")
    if path.exists() and path.read_bytes() != raw:
        raise ValueError("來源快照衝突")
    if not path.exists():
        path.write_bytes(raw)
    metadata = {
        "source_id": source_id, "source_url": url, "fetched_url": fetched_url,
        "retrieved_at": stamp(now or datetime.now(timezone.utc)), "content_type": content_type,
        "snapshot_path": path.relative_to(risk_path(".")).as_posix(),
        "snapshot_sha256": checksum, "byte_length": len(raw),
        "review_status": "UNVERIFIED", "may_activate_rule": False,
    }
    metadata_path = directory / (source_id + "-" + checksum[:16] + ".json")
    if metadata_path.exists():
        # 同一原文重抓保留首次擷取資訊，不把新時間覆蓋舊稽核依據。
        return read_json(metadata_path)
    write_new_json(metadata_path, metadata)
    return metadata


def verify_snapshot(source):
    """核對已保存原文的SHA-256；網址或雜湊本身不證明法律適用性。"""
    validate_url(source["source_url"])
    validate_url(source.get("fetched_url", source["source_url"]))
    path = risk_path(source["snapshot_path"])
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != source["snapshot_sha256"]:
        raise ValueError("法規原文快照遺失或雜湊不符")


def revise_catalog(catalog_path, rule_id, after, editor, reason, new_version, output, now=None, allow_source_update=False):
    """人工修訂產生新版本及不可覆寫audit，保留原始來源，不自動發布政策。"""
    if not editor.strip() or not reason.strip():
        raise ValueError("人工調整必填修訂者與理由")
    catalog = read_json(risk_path(catalog_path))
    if new_version == catalog["version"]:
        raise ValueError("修訂必須使用新版本")
    index = next((i for i, r in enumerate(catalog["rules"]) if r["rule_id"] == rule_id), None)
    if index is None or after["rule_id"] != rule_id:
        raise ValueError("規則識別不一致")
    before = catalog["rules"][index]
    # 來源不可在改解釋時被悄悄更換；新來源需先另行匯入並重新核對。
    if after["source"] != before["source"]:
        if not allow_source_update:
            raise ValueError("修訂解釋不可替換原始來源；請使用replace-rule-source明確換版")
        verify_snapshot(after["source"])
        if after["source"].get("review_status") != "HUMAN_CONFIRMED":
            raise ValueError("替換來源必須明確記錄HUMAN_CONFIRMED人工確認")
        after = {**after, "source": {**after["source"], "reviewed_by": editor,
                 "reviewed_at": stamp(now or datetime.now(timezone.utc))}}
    event = {"rule_id": rule_id, "before": before, "after": after, "editor": editor,
             "reason": reason, "edited_at": stamp(now or datetime.now(timezone.utc)),
             "old_version": catalog["version"], "new_version": new_version}
    catalog["version"] = new_version
    catalog["rules"][index] = after
    catalog.setdefault("revision_history", []).append(event)
    write_new_json(output, catalog)
    return catalog

