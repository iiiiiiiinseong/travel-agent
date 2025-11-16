from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from fast_api.service import service


router = APIRouter()


@router.get("/")
def health():
    return {"status": "Google Flight agent running"}


@router.post("/flight_search")
def airbnb_search():
    restult = {"result": service.run_flight()}
    return restult
