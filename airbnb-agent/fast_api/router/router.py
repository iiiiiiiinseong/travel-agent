from fastapi import APIRouter, Query
from pydantic import BaseModel
from fast_api.service import service
import os

router = APIRouter()

class RequestData(BaseModel):
    text: str

@router.get("/")
def health():
    return {"status": "Airbnb agent running"}

@router.get("/airbnb_search")
def airbnb_search(
    destination: str = Query(..., description="Destination city or location for Airbnb search")
):
    # 라우터 테스트 curl -> curl -X GET "http://localhost:6005/airbnb_search?destination=Seoul"
    result = service.run_airbnb(destination)
    return {"result": result}