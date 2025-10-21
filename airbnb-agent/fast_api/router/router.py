# airbnb-agent/app/router/airbnb.py
from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from fast_api.service import service

router = APIRouter()


class AirbnbRequest(BaseModel):
    destination: Optional[str] = Field(
        default=None, description="희망 여행지 도시 또는 지역"
    )
    check_in: Optional[str] = Field(
        default=None, description="체크인 날짜 (ISO 8601 권장)"
    )
    check_out: Optional[str] = Field(
        default=None, description="체크아웃 날짜 (ISO 8601 권장)"
    )
    guests: Optional[int] = Field(
        default=None, description="여행 인원 수"
    )
    budget: Optional[int] = Field(
        default=None, description="예상 예산"
    )
    currency: Optional[str] = Field(
        default=None, description="예산 통화 (예: KRW, USD)"
    )
    notes: Optional[str] = Field(
        default=None, description="추가 요청 사항"
    )
    query: Optional[str] = Field(
        default=None, description="기타 검색용 질의 문자열"
    )

    def to_payload(self) -> dict:
        return {
            "destination": self.destination,
            "check_in": self.check_in,
            "check_out": self.check_out,
            "guests": self.guests,
            "budget": self.budget,
            "currency": self.currency,
            "notes": self.notes,
            "query": self.query,
        }


@router.post("/process")
async def process(request: Request, data: AirbnbRequest):
    correlation_id = request.headers.get("X-Request-ID")
    return await service.process_trip_payload(data.to_payload(), correlation_id)


@router.get("/")
def health():
    return {"status": "Airbnb agent running"}
