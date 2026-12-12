"""Shared contract validation and canonical identifiers."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parent.parent


def read_json(path):
    """以 UTF-8 讀取 JSON 檔案，回傳解析後的 Python 物件。
    
    僅處理讀檔與解析，不代表資料已符合業務 Schema；錯誤直接向上傳遞。"""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    """建立必要父目錄，將 Python 物件寫成可閱讀的 UTF-8 JSON。
    
    保留中文字並拒絕 NaN/Infinity；會覆寫指定檔案，不自行做版本管理。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def digest(value):
    """將內容依鍵名排序並緊縮序列化，回傳 SHA-256 十六進位識別值。
    
    用於內容綁定與重送辨識；不是數位簽章，也不提供權限或來源認證。
    鍵順序不影響結果，但字串格式與陣列順序會影響；呼叫者應原樣回傳綁定值。
    匯出時也採相同 JSON 序列化口徑，再比對實際 UTF-8 bytes 的雜湊。"""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def parse_time(value):
    """解析含時區的 ISO 8601 時間，將 Z 視為 UTC。
    
    回傳帶時區的 datetime；沒有時區時拒絕，避免不同電腦時間口徑混用。"""
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    return result


def validate(name, value):
    """以本地 JSON Schema 驗證 value；name 不含 .json 副檔名。
    
    註冊所有本地 Schema 以解析跨檔 $ref，並啟用日期與時間格式檢查。
    成功無回傳值；失敗以欄位路徑整理成 ValueError，不執行業務風控計算。
    Schema 通過只保證結構與格式；AR/AP 恆等式、報價時效、比例與文件真偽
    不由此函式證明。控制器還須執行相應業務檢查。"""
    # $id 雖長得像網址，實際由本地 registry 解析，不需要上網下載 Schema。
    resources = []
    for path in (ROOT / "schemas").glob("*.json"):
        schema = read_json(path)
        resources.append((schema["$id"], Resource.from_contents(schema)))
    schema = read_json(ROOT / "schemas" / f"{name}.json")
    validator = Draft202012Validator(schema, registry=Registry().with_resources(resources), format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(value), key=lambda e: str(list(e.path)))
    if errors:
        raise ValueError("; ".join(f"{'/'.join(map(str, e.path)) or '$'}: {e.message}" for e in errors))
