"""AI輸出為有引用的研究結果與允許清單內的檢查要求，不是可執行Python或SQL。"""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class StrictData(BaseModel):
    """拒絕未知欄位，避免模型把未實作的判斷藏在額外屬性。"""
    model_config = ConfigDict(extra="forbid")


class Citation(StrictData):
    """每個引用必須指向本輪實際讀過的文件及存在的原文片段。"""
    document_id: str
    quote: str = Field(min_length=8, max_length=1800)


class Condition(StrictData):
    """適用性只讀已知公司／商品事實，不接受模型自行提供公司事實。"""
    field: Literal["jurisdiction", "is_public_company", "is_financial_institution", "product", "purpose"]
    equals: str


class Assertion(StrictData):
    """把AI閱讀結果轉成有限種類的硬檢工具；無法表示時必須UNSUPPORTED。"""
    kind: Literal["EVIDENCE_PRESENT", "DISTINCT_ROLES", "RISK_INDEPENDENCE", "MIN_HEDGING_REVIEWS", "LIMITS_DEFINED", "UNSUPPORTED"]
    fields: list[str]
    threshold: int | None
    explanation: str


class LegalRule(StrictData):
    """AI提取的一條外規，保留適用條件、來源、限制與待人工問題。"""
    rule_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    title: str
    article: str
    disposition: Literal["APPLIES", "DEFERRED", "NOT_APPLICABLE", "UNKNOWN"]
    conditions: list[Condition]
    reason: str
    citations: list[Citation] = Field(min_length=1, max_length=4)
    assertions: list[Assertion]
    required_evidence: list[str]
    limitations: str


class TopicAssessment(StrictData):
    """每個研究範圍都要說明處理結果，不能以沒有搜尋結果當作沒有義務。"""
    topic: Literal["DERIVATIVES_GOVERNANCE", "FX_SETTLEMENT", "TAX_ACCOUNTING"]
    disposition: Literal["COVERED", "DEFERRED", "NEEDS_REVIEW"]
    reason: str
    document_ids: list[str]


class PolicyResearch(StrictData):
    """完成研究前須處理全部指定議題；有未知／未支援項目不會發布READY。"""
    topics: list[TopicAssessment]
    rules: list[LegalRule] = Field(min_length=1, max_length=20)
    unresolved_questions: list[str]


class AgentConclusion(StrictData):
    """模型最後只能引用工具建立的artifact；不能自製核准或最終金額。"""
    status: Literal["COMPLETED", "NEEDS_DATA", "MANUAL_REVIEW"]
    summary: str
    artifact_id: str | None
    remaining_gaps: list[str]

