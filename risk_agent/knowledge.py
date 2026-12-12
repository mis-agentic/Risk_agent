"""知識檢索的擴充接口，尚未被臺灣兩階段控制器呼叫。

目前僅搜尋呼叫者指定目錄的 .txt/.md，下載的 .raw 不會自動轉成可檢索文件。
沒有向量嵌入、條文切分或適用日期篩選；未來完整 RAG 仍須補來源與證據引用。
"""
from pathlib import Path
from typing import Protocol


class Retriever(Protocol):
    def search(self, query: str, limit: int = 5) -> list[dict]:
        """定義檢索器介面：輸入查詢與筆數上限，回傳證據候選清單。
        
        Protocol 僅描述契約，沒有提供具體檢索或 RAG 實作。"""
        ...


class LocalTextRetriever:
    def __init__(self, directory):
        """指定本地文件根目錄；本方法不讀檔、不下載，也不建立向量索引。"""
        self.directory = Path(directory)

    def search(self, query, limit=5):
        """以空白分詞及字面出現次數搜尋本地 .txt/.md 檔案。
        
        回傳排序後的路徑、分數與文件開頭摘要，並標記為未驗證檢索結果。
        摘要未必位於命中段落；此工具尚未接入審查，也不是完整語意 RAG。"""
        terms = query.lower().split()
        hits = []
        for path in self.directory.rglob("*"):
            if path.suffix not in {".txt", ".md"}:
                continue
            content = path.read_text(encoding="utf-8")
            # 僅為關鍵字基線：沒有中文斷詞、語意向量、條文切分或 metadata 篩選。
            score = sum(content.lower().count(term) for term in terms)
            if score:
                hits.append({"path": str(path), "score": score, "excerpt": content[:1500], "status": "UNVERIFIED_RETRIEVAL_ONLY"})
        return sorted(hits, key=lambda h: (-h["score"], h["path"]))[:limit]


class AgentPlanner(Protocol):
    """Future LLM adapter. May recommend tools; never changes approved policy.

    Controller must validate tool arguments and enforce mandatory checks.
    No LLM provider or API key is assumed in this scaffold.
    """
    def recommend(self, case_state: dict, available_tools: list[str]) -> dict:
        """定義未來 LLM 工具選擇入口，輸入案件狀態與允許使用的工具名稱。
        
        回傳結構化行動建議；本介面尚無模型實作，不能略過強制風控檢查。"""
        ...
