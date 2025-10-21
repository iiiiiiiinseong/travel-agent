# airbnb-agent/app/router/airbnb.py
from fastapi import APIRouter, Query
from pydantic import BaseModel
from fast_api.service import service
import os

router = APIRouter()

class RequestData(BaseModel):
    text: str

@router.post("/process")
async def process(data: RequestData):
    return {"received": service.process_text(data.text)}

@router.get("/")
def health():
    return {"status": "Airbnb agent running"}


# 여기서부터 test

@router.get("/test_airbnb")
def test_airbnb(
    destination: str = Query(..., description="Destination city or location for Airbnb search")
):
    """
    Airbnb MCP 테스트 엔드포인트
    GET /airbnb/test_airbnb?destination=Seoul
    """

    # Airbnb MCP 실행
    result = service.run_airbnb(destination)
    return {"destination": destination, "result": result}