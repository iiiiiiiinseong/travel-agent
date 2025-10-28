from fastapi import APIRouter, Query
from fast_api.service import service
import os

router = APIRouter()

@router.get("/")
def health():
    return {"status": "Airbnb agent running"}

@router.get("/airbnb_search")
def airbnb_search(
    destination: str = Query(..., description="Destination city or location for Airbnb search"),
    placeId: None,
    checkin: str = Query(..., description="checkin"),
    checkout: str = Query(..., description="checkout"),
    adults: str = Query(..., description="adults"),
    children: str = Query(..., description="children"),
    infants: str = Query(..., description="infants"),
    pets: str = Query(..., description="pets"),
    minPrice: str = Query(..., description="minPrice"),
    maxPrice: str = Query(..., description="maxPrice"),
    cursor: str = Query(..., description="cursor"),
):
    # 라우터 테스트 curl -> curl -X GET "http://localhost:6005/airbnb_search?destination=Seoul"
    result = service.run_airbnb(destination)
    return {"result": result}