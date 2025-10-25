from typing import Optional, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from fast_api.service import service

router = APIRouter()


class TravelPlanRequest(BaseModel):
    location: str = Field(..., description="검색할 위치 (예: '서울, 대한민국')")
    place_id: Optional[str] = Field(
        None, description="Google Maps Place ID (제공 시 location보다 우선)"
    )
    checkin: Optional[str] = Field(
        None, description="체크인 날짜 (YYYY-MM-DD)"
    )
    checkout: Optional[str] = Field(
        None, description="체크아웃 날짜 (YYYY-MM-DD)"
    )
    adults: int = Field(1, ge=1, description="성인 수")
    children: int = Field(0, ge=0, description="자녀 수")
    infants: int = Field(0, ge=0, description="유아 수")
    pets: int = Field(0, ge=0, description="반려동물 수")
    min_price: Optional[int] = Field(
        None, description="1박당 최소 가격"
    )
    max_price: Optional[int] = Field(
        None, description="1박당 최대 가격"
    )
    cursor: Optional[str] = Field(
        None, description="페이징 처리를 위한 커서"
    )
    notes: Optional[str] = Field(
        None, description="선호 일정, 특이사항 등 추가 메모"
    )

    def to_dict(self) -> dict:
        return {
            "location": self.location,
            "place_id": self.place_id,
            "checkin": self.checkin,
            "checkout": self.checkout,
            "adults": self.adults,
            "children": self.children,
            "infants": self.infants,
            "pets": self.pets,
            "min_price": self.min_price,
            "max_price": self.max_price,
            "cursor": self.cursor,
            "notes": self.notes,
        }


class FeedbackRequest(BaseModel):
    plan_id: str = Field(..., description="피드백을 남길 플랜 ID")
    rating: Optional[int] = Field(
        default=None, ge=1, le=5, description="5점 만점 사용자 평점"
    )
    comment: Optional[str] = Field(
        default=None,
        max_length=2000,
        description="자유 입력 피드백",
    )
    target_stage: Optional[str] = Field(
        default=None, description="피드백 대상 단계 (overall/lodging/itinerary/review)"
    )
    retrigger_stage: Optional[str] = Field(
        default=None,
        description="재실행을 원하는 단계 (full/action_plan/lodging/itinerary/review)",
    )
    source: Optional[str] = Field(
        default="user", description="피드백 출처 (예: user/tester)"
    )
    user_action: Optional[str] = Field(
        default=None,
        description="사용자 친화 액션 키 (예: regenerate_all, refresh_lodging)",
    )


class RetryRequest(BaseModel):
    stage: Literal["full", "action_plan", "lodging", "itinerary", "review"] = Field(
        "full", description="재실행을 시작할 단계"
    )
    user_action: Optional[str] = Field(
        default=None,
        description="사용자 친화 액션 키 (예: regenerate_all, refresh_itinerary)",
    )
    notes: Optional[str] = Field(
        default=None,
        description="재실행 시 반영하고 싶은 수정 요청 메모",
    )


@router.post("/plan", summary="여행 액션 플랜 생성")
async def create_plan(
    request: TravelPlanRequest,
    x_request_id: Optional[str] = Header(None, convert_underscores=False),
    x_plan_id: Optional[str] = Header(None, convert_underscores=False),
):
    result = await service.orchestrate_plan(
        request.to_dict(),
        correlation_id=x_request_id,
        plan_id=x_plan_id,
    )
    return result


@router.get("/send_request")
async def send_request():
    return {"status": "ok"}


@router.post("/feedback", summary="사용자 피드백 수집")
async def submit_feedback(
    request: FeedbackRequest,
    x_request_id: Optional[str] = Header(None, convert_underscores=False),
):
    payload = request.dict(exclude_none=True)
    try:
        return await service.submit_feedback(payload, correlation_id=x_request_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/plan/{plan_id}/status", summary="플랜 진행 상태 조회")
async def plan_status(plan_id: str):
    try:
        return service.get_plan_status(plan_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/plan/{plan_id}/retry", summary="저장된 플랜 재실행")
async def retry_plan(
    plan_id: str,
    request: RetryRequest,
    x_request_id: Optional[str] = Header(None, convert_underscores=False),
):
    try:
        return await service.rerun_plan(
            plan_id,
            stage=request.stage,
            correlation_id=x_request_id,
            user_action=request.user_action,
            user_note=request.notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
