from typing import Optional

from fastapi import APIRouter, Header
from pydantic import BaseModel, Field

from fast_api.service import service

router = APIRouter()


class TravelPlanRequest(BaseModel):
    destination: str = Field(..., description="여행할 도시 또는 지역")
    check_in: Optional[str] = Field(
        None, description="체크인 날짜 (ISO 8601 형식 권장)"
    )
    check_out: Optional[str] = Field(
        None, description="체크아웃 날짜 (ISO 8601 형식 권장)"
    )
    guests: int = Field(1, ge=1, description="총 여행 인원 수")
    budget: Optional[int] = Field(
        None, description="예산 (통화 단위는 별도 협의 필요)"
    )
    notes: Optional[str] = Field(
        None, description="선호 일정, 특이사항 등 추가 메모"
    )

    def to_dict(self) -> dict:
        return {
            "destination": self.destination,
            "check_in": self.check_in,
            "check_out": self.check_out,
            "guests": self.guests,
            "budget": self.budget,
            "notes": self.notes,
        }


@router.post("/plan", summary="여행 액션 플랜 생성")
async def create_plan(
    request: TravelPlanRequest,
    x_request_id: Optional[str] = Header(None, convert_underscores=False),
):
    result = service.create_action_plan(
        request.to_dict(),
        correlation_id=x_request_id,
    )
    return result


@router.get("/send_request")
async def send_request():
    return service.call_airbnb("hello from master 양인성은 바보입니다.")

