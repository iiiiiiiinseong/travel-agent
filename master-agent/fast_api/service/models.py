"""마스터 에이전트에서 사용하는 Pydantic 모델과 상수 정의."""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Literal
from pydantic import BaseModel


class AirbnbListing(BaseModel):
    name: str
    price: str
    duration: str
    location: str
    url: str
    description: str
    amenities: str
    houserules: str
    avgrating: str

class AirbnbResult(BaseModel):
    result: List[AirbnbListing]
    note: Optional[str] = None


class TravelPlanSection(BaseModel):
    summary: str
    listings: List[AirbnbListing]
    note: Optional[str] = None


class TravelReport(BaseModel):
    summary: str
    lodging: TravelPlanSection
    itinerary_markdown: str


PlanRetryStage = Literal["full", "action_plan", "content", "lodging", "itinerary", "review"]


STAGE_LABELS: Dict[str, str] = {
    "action_plan": "여행 플랜 설계",
    "agents": "에이전트 협업",
    "content": "여행 콘텐츠 수집",
    "lodging": "숙소 정보 수집",
    "itinerary": "맞춤 일정 생성",
    "review": "플랜 품질 검토",
    "finalize": "최종 패키징",
}


USER_ACTION_OPTIONS: Dict[str, Dict[str, str]] = {
    "regenerate_all": {
        "stage": "full",
        "label": "전체 일정 다시 만들기",
        "description": "입력 내용을 기준으로 전체 프로세스를 처음부터 다시 실행합니다.",
    },
    "refresh_lodging": {
        "stage": "lodging",
        "label": "숙소 추천만 새로 받기",
        "description": "기존 플랜을 유지하고 숙소 추천 단계만 다시 실행합니다.",
    },
    "refresh_content": {
        "stage": "content",
        "label": "콘텐츠 다시 찾기",
        "description": "구축된 플랜을 유지하고 여행 콘텐츠 추천만 새로 수집합니다.",
    },
    "refresh_itinerary": {
        "stage": "itinerary",
        "label": "맞춤 일정만 다시 만들기",
        "description": "숙소 정보를 유지하고 일정 작성 단계만 다시 실행합니다.",
    },
    "refresh_review": {
        "stage": "review",
        "label": "리뷰만 다시 확인",
        "description": "생성된 일정은 유지하고 품질 검토 단계만 다시 실행합니다.",
    },
}
