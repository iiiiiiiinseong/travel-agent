import random
from typing import Dict, Optional
from uuid import uuid4

MOCK_LISTINGS = [
    {
        "name": "Hanok Stay Bukchon",
        "price": "₩320,000",
        "duration": "4 nights",
        "location": "종로구, 서울",
        "url": "https://example.com/hanok-bukchon",
    },
    {
        "name": "Skyline View Apartment",
        "price": "₩410,000",
        "duration": "4 nights",
        "location": "용산구, 서울",
        "url": "https://example.com/skyline-view",
    },
    {
        "name": "Cozy Family Loft",
        "price": "₩280,000",
        "duration": "4 nights",
        "location": "마포구, 서울",
        "url": "https://example.com/cozy-loft",
    },
    {
        "name": "Luxury Riverside Condo",
        "price": "₩520,000",
        "duration": "4 nights",
        "location": "송파구, 서울",
        "url": "https://example.com/riverside-condo",
    },
    {
        "name": "Modern Downtown Studio",
        "price": "₩260,000",
        "duration": "4 nights",
        "location": "중구, 서울",
        "url": "https://example.com/downtown-studio",
    },
]


def _select_mock_listings(limit: int = 3) -> list:
    return random.sample(MOCK_LISTINGS, k=min(limit, len(MOCK_LISTINGS)))


async def process_trip_payload(
    payload: Dict[str, any], correlation_id: Optional[str] = None
) -> Dict[str, any]:
    correlation_id = correlation_id or str(uuid4())

    listings = _select_mock_listings()

    return {
        "status": "success",
        "message": "숙소 후보를 생성했습니다. (목업 데이터)",
        "correlation_id": correlation_id,
        "result": listings,
        "note": "실제 Airbnb 데이터 연동은 추후 MCP 서버 완성 후 연결됩니다.",
    }
