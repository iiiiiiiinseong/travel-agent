from typing import Optional

from fastapi import APIRouter, Header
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


@router.post("/plan", summary="여행 액션 플랜 생성")
async def create_plan(
    request: TravelPlanRequest,
    x_request_id: Optional[str] = Header(None, convert_underscores=False),
):
    result = await service.orchestrate_plan(
        request.to_dict(),
        correlation_id=x_request_id,
    )
    return result


@router.get("/send_request")
async def send_request():
    return {"status": "ok"}
