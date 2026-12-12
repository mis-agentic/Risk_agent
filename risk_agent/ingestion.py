"""獨立的唯讀來源下載工具，尚未串入 prepare／review 主流程。

只保存原文與取得資訊；不解析法條、不比較修法、不建立向量索引，也不會
把下載結果自動加入 tw_policy.json。原始資料一律維持未驗證狀態。
"""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.request import Request, urlopen

from .contracts import ROOT, read_json, write_json


def fetch_source(source_id, user_agent, output_dir, store):
    """依來源目錄下載原始資料，保存檔案、雜湊及來源 metadata。
    
    輸入為 source_id、User-Agent、輸出目錄與 Store；回傳快照 metadata。
    只處理目前臺灣來源目錄中設定 download_url 的來源；不自動把原文啟用為規則。
    下載或內容驗證失敗會拋出錯誤；成功仍為 UNVERIFIED，不會發布規則。"""
    catalog = read_json(ROOT / "config" / "sources.json")
    source = next((s for s in catalog["sources"] if s["source_id"] == source_id), None)
    if source is None:
        raise ValueError("Unknown source_id")
    if not source.get("download_url"):
        raise ValueError("此來源目前只有查詢／文件入口，尚未實作下載介接；請參閱 docs/resources.md")
    if not user_agent.strip():
        raise ValueError("請提供包含專案名稱與聯絡方式的 User-Agent")
    req = Request(source["download_url"], headers={"User-Agent": user_agent, "Accept": "application/json,text/plain,*/*"})
    # 單次唯讀下載，不做平行爬取或自動重試；失敗時不會產生已核准規則。
    with urlopen(req, timeout=20) as response:
        raw = response.read(10_000_001)
        if len(raw) > 10_000_000:
            raise ValueError("Snapshot exceeds 10 MB demo limit")
        content_type = response.headers.get("Content-Type", "")
        # 保留的舊美國來源專用驗證；現行臺灣目錄沒有此 source_id。
        # 臺灣網頁目前只作原文快照，HTTP成功不能證明內容正確、最新或適用。
        if source["source_id"] == "sec_submissions":
            import json
            payload = json.loads(raw)
            if str(payload.get("cik")).lstrip("0") != "1045810" or "filings" not in payload:
                raise ValueError("SEC response is not the expected NVIDIA submissions JSON")
        final_url = response.url
    checksum = sha256(raw).hexdigest()
    # 以來源與內容雜湊識別快照；相同內容重抓會共用檔案，非每次抓取各存一份。
    snapshot_id = source_id + "-" + checksum
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{snapshot_id}.raw"
    target.write_bytes(raw)
    metadata = {
        "snapshot_id": snapshot_id, "source_id": source_id,
        "requested_url": source["download_url"], "final_url": final_url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(), "sha256": checksum,
        "content_type": content_type, "path": str(target.resolve()),
        "status": "UNVERIFIED", "may_activate_rule": False,
    }
    write_json(directory / f"{snapshot_id}.metadata.json", metadata)
    store.save_source(metadata)
    return metadata
