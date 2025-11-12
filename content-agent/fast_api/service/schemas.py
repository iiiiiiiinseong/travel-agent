"""콘텐츠 에이전트 스키마 정의."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, validator


class PartyInfo(BaseModel):
    adults: int = Field(2, ge=0, description="성인 수")
    children: int = Field(0, ge=0, description="어린이 수")
    infants: int = Field(0, ge=0, description="영유아 수")
    seniors: int = Field(0, ge=0, description="노년층 수")
    pets: int = Field(0, ge=0, description="동반 반려동물 수")


class ContentSearchRequest(BaseModel):
    destination: str = Field(..., description="검색할 여행지")
    start_date: Optional[date] = Field(None, description="여행 시작일")
    end_date: Optional[date] = Field(None, description="여행 종료일")
    interests: List[str] = Field(default_factory=list, description="관심 키워드 목록")
    notes: Optional[str] = Field(None, description="추가 요청 메모")
    party: PartyInfo = Field(default_factory=PartyInfo, description="동행 인원 구성")
    correlation_id: Optional[str] = Field(None, description="요청 추적용 ID")

    @validator("interests", pre=True)
    def _normalize_interests(cls, value: Any) -> List[str]:
        if not value:
            return []
        if isinstance(value, str):
            cleaned = value.strip()
            return [cleaned.lower()] if cleaned else []
        return [str(item).strip().lower() for item in value if str(item).strip()]

    def with_correlation_id(self, correlation_id: Optional[str]) -> ContentSearchRequest:
        value = correlation_id or self.correlation_id
        if value == self.correlation_id:
            return self
        return self.copy(update={"correlation_id": value})


class ContentFeedback(BaseModel):
    highlight_ids: List[str] = Field(default_factory=list, description="특히 마음에 든 장소 ID 목록")
    disliked_ids: List[str] = Field(default_factory=list, description="제외하고 싶은 장소 ID 목록")
    additional_notes: Optional[str] = Field(None, description="추가 요청 메모")


class ContentRefineRequest(BaseModel):
    filters: ContentSearchRequest
    feedback: ContentFeedback
    correlation_id: Optional[str] = Field(None, description="요청 추적용 ID")

    def with_correlation_id(self, correlation_id: Optional[str]) -> ContentRefineRequest:
        value = correlation_id or self.correlation_id or self.filters.correlation_id
        updated_filters = self.filters.with_correlation_id(value)
        if value == self.correlation_id and updated_filters == self.filters:
            return self
        return self.copy(update={"correlation_id": value, "filters": updated_filters})


class ResearchNote(BaseModel):
    source: Literal["google_maps", "naver_search", "llm"]
    insight: str = Field(..., description="요약된 인사이트")


class ContentRecommendation(BaseModel):
    id: Optional[str] = Field(None, description="외부 시스템에서 제공하는 ID 또는 place_id")
    name: str = Field(..., description="추천 장소 이름")
    category: Optional[str] = Field(None, description="카테고리 (예: restaurant, cafe)")
    description: Optional[str] = Field(None, description="간단한 설명")
    address: Optional[str] = Field(None, description="주소 정보")
    highlights: List[str] = Field(default_factory=list, description="핵심 추천 포인트")
    tags: List[str] = Field(default_factory=list, description="태그 목록")
    url: Optional[str] = Field(None, description="상세 정보 URL (공식 사이트, 블로그 등)")
    map_url: Optional[str] = Field(None, description="지도 링크 (Google Maps 등)")
    price_range: Optional[str] = Field(None, description="가격대 또는 객단가 정보")
    average_spend: Optional[str] = Field(None, description="1인 평균 지출 또는 추천 예산")
    rating: Optional[float] = Field(None, description="평균 평점")
    review_count: Optional[int] = Field(None, description="리뷰 수")
    signature_menu: List[str] = Field(default_factory=list, description="대표 메뉴 목록")
    tips: Optional[str] = Field(None, description="방문 팁 또는 참고 사항")
    source: Literal["google_maps", "naver_search", "combined"] = Field(
        "google_maps", description="주요 출처"
    )


class ToolUsage(BaseModel):
    tool: str = Field(..., description="사용한 MCP 도구 이름")
    notes: Optional[str] = Field(None, description="추가 설명 또는 사용 목적")


class ContentMetadata(BaseModel):
    generated_at: str = Field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")
    filters: Dict[str, Any] = Field(default_factory=dict)
    tool_usage: List[ToolUsage] = Field(default_factory=list)


class ContentAgentPayload(BaseModel):
    summary: str
    research: List[ResearchNote]
    recommendations: List[ContentRecommendation]


class ContentSearchResponse(BaseModel):
    status: Literal["success", "partial", "error"]
    summary: str
    research: List[ResearchNote]
    recommendations: List[ContentRecommendation]
    metadata: ContentMetadata


__all__ = [
    "ContentAgentPayload",
    "ContentFeedback",
    "ContentMetadata",
    "ContentRecommendation",
    "ContentRefineRequest",
    "ContentSearchRequest",
    "ContentSearchResponse",
    "PartyInfo",
    "ResearchNote",
    "ToolUsage",
]
