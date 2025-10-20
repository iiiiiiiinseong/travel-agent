from fastapi import APIRouter
from fast_api.service import service

router = APIRouter()

@router.get("/send_request")
async def send_request():
    return service.call_airbnb("hello from master 양인성은 바보입니다.")
