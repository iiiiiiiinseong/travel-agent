# airbnb-agent/app/router/airbnb.py
from fastapi import APIRouter
from pydantic import BaseModel
from fast_api.service import service

router = APIRouter()

class RequestData(BaseModel):
    text: str

@router.post("/process")
async def process(data: RequestData):
    return {"received": service.process_text(data.text)}

@router.get("/")
def health():
    return {"status": "Airbnb agent running"}
