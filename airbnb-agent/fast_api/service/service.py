from datetime import datetime
from typing import Any, Dict, Optional
import uuid


def _build_mock_listing(payload: Dict[str, Any]) -> Dict[str, Any]:
    destination = payload.get("destination") or payload.get("query") or "미정"
    check_in = payload.get("check_in") or "날짜 미정"
    check_out = payload.get("check_out") or "날짜 미정"
    guests = payload.get("guests") or 1

    return {
        "id": f"demo-{uuid.uuid4().hex[:8]}",
        "name": f"{destination}에서 즐기는 테스트 숙소",
        "price_per_night": 120000,
        "currency": payload.get("currency") or "KRW",
        "address": f"{destination} 중심가",
        "max_guests": guests + 1,
        "check_in": check_in,
        "check_out": check_out,
        "amenities": ["와이파이", "주방", "세탁기"],
        "last_updated": datetime.utcnow().isoformat() + "Z",
    }


def process_trip_payload(
    payload: Dict[str, Any], correlation_id: Optional[str] = None
) -> Dict[str, Any]:
    correlation_id = correlation_id or str(uuid.uuid4())
    listings = [_build_mock_listing(payload)]
    summary = f"{len(listings)}건의 숙소 후보를 생성했습니다."

    return {
        "status": "success",
        "message": "숙소 후보를 생성했습니다.",
        "correlation_id": correlation_id,
        "data": {
            "listings": listings,
            "summary": summary,
            "currency": payload.get("currency") or "KRW",
            "insights": {
                "note": "현재는 목업 데이터가 사용됩니다.",
            },
        },
    }

