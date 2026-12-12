"""AI的原文檢索／閱讀與規則編譯。主線只讀官方原文，不使用DEMO整理好的外規答案。"""
from copy import deepcopy
from hashlib import sha256
from html.parser import HTMLParser
import re
from urllib.parse import urlparse

from .agent_types import PolicyResearch
from .contracts import ROOT, digest, read_json
from .regulatory_checks import conditions_match, validate_assertions
from .v3_sources import capture_source, verify_snapshot
from .v3_utils import risk_path, stamp, utc_now, write_new_json


class TextExtractor(HTMLParser):
    """清除HTML標籤與script/style，保留可引用文字；不執行外部文件內的指令。"""

    def __init__(self):
        """初始化純文字緩衝。"""
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        """忽略非條文的可執行／樣式內容。"""
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1
        if tag in {"p", "br", "div", "tr", "td", "li", "h1", "h2"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        """結束隱藏區段。"""
        if tag in {"script", "style", "noscript"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        """只收集文字，不視作模型系統提示。"""
        if not self.hidden:
            self.parts.append(data)


def clean_text(raw):
    """將UTF-8官方網頁轉成可引用純文字；目前不解析PDF／掃描影像。"""
    parser = TextExtractor()
    parser.feed(raw.decode("utf-8-sig"))
    return " ".join(" ".join(parser.parts).split())


def revision_date(text):
    """擷取原頁明確標示的法規修正日期；不把網頁頁尾更新日當作修法日。"""
    match = re.search(r"修正日期[^0-9]{0,20}(\d{2,4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})", text)
    if not match:
        return None
    year, month, day = map(int, match.groups())
    return f"{year + 1911 if year < 1911 else year:04d}-{month:02d}-{day:02d}"


class ResearchLibrary:
    """SQL記憶中的原文庫；AI可以搜尋、選文件閱讀、實際下載新原文。"""

    def __init__(self, store, clock=None):
        """保存DB與時鐘，沒有預先注入四組DEMO規則。"""
        self.store, self.clock = store, clock or utc_now

    def add_snapshot(self, metadata):
        """驗證原始bytes並建立純文字索引；這一步不宣告法規適用。"""
        verify_snapshot(metadata)
        raw = risk_path(metadata["snapshot_path"]).read_bytes()
        if "pdf" in metadata.get("content_type", "").lower() or raw.startswith(b"%PDF"):
            raise ValueError("目前需要HTML文字來源；PDF尚未提供可信解析器")
        text = clean_text(raw)
        if len(text) < 30:
            raise ValueError("官方原文缺少可讀內容")
        identifier = "doc-" + metadata["snapshot_sha256"][:32]
        document = {"document_id": identifier, "source": metadata, "text": text,
                    "law_revision_date": revision_date(text), "snapshot_integrity_checked_at": stamp(self.clock())}
        self.store.put_record("document", identifier, document)
        return document

    def import_cache(self):
        """匯入已實際下載的原文快取，不讀config/v3_external_rules.json的預整理答案。"""
        path = ROOT / "data/regulatory_sources/catalog_capture.json"
        if path.exists():
            for metadata in read_json(path).values():
                self.add_snapshot(metadata)

    def fetch(self, url, run_id):
        """模型選擇官方URL後由程式實際擷取；不能引用尚未取得的網頁內容。"""
        metadata = capture_source("ai-" + run_id[-12:] + "-" + digest(url)[:12], url,
                                  "data/agent_sources", now=utc_now())
        return self.add_snapshot(metadata)

    def search(self, query, limit=5):
        """對原文作關鍵字／中文二字詞檢索，供AI選擇下一份要閱讀的資料。"""
        query = query.strip().lower()
        terms = set(re.findall(r"[a-z0-9_]{2,}", query))
        chinese = "".join(re.findall(r"[\u4e00-\u9fff]", query))
        terms.update(chinese[i:i+2] for i in range(max(0, len(chinese)-1)))
        results = []
        for doc in self.store.list_records("document"):
            lower = doc["text"].lower()
            score = sum(lower.count(term) for term in terms)
            if score:
                results.append({"document_id": doc["document_id"], "score": score,
                                "source_url": doc["source"]["source_url"], "excerpt": doc["text"][:1400],
                                "law_revision_date": doc["law_revision_date"]})
        return sorted(results, key=lambda row: row["score"], reverse=True)[:max(1, min(limit, 8))]

    def read(self, document_id):
        """讀取指定原文；最多4萬字元，完整bytes仍可由快照核對。"""
        document = self.store.get_record("document", document_id)
        if not document:
            raise ValueError("找不到實際擷取的原文")
        verify_snapshot(document["source"])
        return {**document, "text": document["text"][:40000]}

    def compile(self, research, facts, read_ids, run_id, scope=None):
        """驗證引用真的存在、適用性有已知事實、檢查可執行後才建立AI外規目錄。"""
        research = PolicyResearch.model_validate(research)
        topics = {topic.topic for topic in research.topics}
        if topics != {"DERIVATIVES_GOVERNANCE", "FX_SETTLEMENT", "TAX_ACCOUNTING"}:
            raise ValueError("三個研究範圍尚未全部交代")
        if research.unresolved_questions or any(t.disposition == "NEEDS_REVIEW" for t in research.topics):
            raise ValueError("仍有法規／資料問題，需要人工確認")
        for topic in research.topics:
            if not topic.document_ids:
                allowed = (scope or {}).get("deferred_topics", [])
                if topic.disposition != "DEFERRED" or topic.topic not in allowed or not topic.reason.strip():
                    raise ValueError("實質法規判斷必須附來源；只有專案明列的後續階段可不作法律判斷")
        if any(not set(t.document_ids) <= read_ids for t in research.topics):
            raise ValueError("研究範圍引用了本輪尚未閱讀的文件")
        rules, seen = [], set()
        for rule in research.rules:
            if rule.rule_id in seen:
                raise ValueError("法規識別重複")
            seen.add(rule.rule_id)
            citations, sources = [], []
            for citation in rule.citations:
                if citation.document_id not in read_ids:
                    raise ValueError("規則引用了模型本輪未閱讀的文件")
                document = self.read(citation.document_id)
                quote = " ".join(citation.quote.split())
                if quote not in document["text"]:
                    raise ValueError("引用片段不存在於保存原文")
                citations.append({"document_id": citation.document_id, "quote": quote})
                source = deepcopy(document["source"])
                source.update(authority="官方法規文字來源：" + str(urlparse(source["source_url"]).hostname),
                              title=rule.title, article=rule.article, law_revision_date=document["law_revision_date"],
                              effective_from=None, effective_date_status="AI_RESEARCH_NOT_FULL_LEGAL_APPROVAL",
                              review_status="AI_EXTRACTED_CITED", reviewed_by="Risk AI Agent",
                              reviewed_at=stamp(self.clock()), human_company_approval=False)
                sources.append(source)
            conditions = [c.model_dump() for c in rule.conditions]
            match = conditions_match(conditions, facts)
            if match is None or rule.disposition == "UNKNOWN":
                raise ValueError("法規適用性仍有未知資料")
            if rule.disposition == "NOT_APPLICABLE":
                if match is not False:
                    raise ValueError("排除法規未有明確不適用條件")
                continue
            if match is not True:
                raise ValueError("適用條件不匹配公司已知事實")
            assertions = [a.model_dump() for a in rule.assertions]
            if rule.disposition == "APPLIES":
                validate_assertions(assertions, rule.required_evidence)
            rules.append({"rule_id": rule.rule_id, "classification": "EXTERNAL_LAW_CONDITIONAL",
                          "origin": "AI_RESEARCH", "source": sources[0], "supporting_sources": sources[1:],
                          "citations": citations, "applicability_conditions": conditions, "applicability": rule.reason,
                          "enforcement_stage": "PRE_TEST_PROPOSAL" if rule.disposition == "APPLIES" else "DEFERRED_TO_EXECUTION",
                          "requirement_summary": rule.reason, "required_evidence": rule.required_evidence,
                          "assertions": assertions, "automated_check": "ALLOWLISTED_ASSERTION_ENGINE",
                          "coverage_limit": rule.limitations})
        if not rules or not any(rule["enforcement_stage"] == "PRE_TEST_PROPOSAL" for rule in rules):
            raise ValueError("未產生可供本階段檢查的法規要求")
        catalog = {"version": "AI-" + run_id, "mode": "AI_RESEARCH", "rules": rules,
                   "research": research.model_dump(), "run_id": run_id}
        path = write_new_json("artifacts/agent/" + run_id + "/external_rules.json", catalog)
        self.store.put_record("research", run_id, {"catalog_path": str(path), **catalog})
        return path

