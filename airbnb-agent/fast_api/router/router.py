from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from fast_api.service import service


router = APIRouter()


class AirbnbSearchRequest(BaseModel):
    destination: str = Field(..., description="Destination city or location for Airbnb search")
    placeId: Optional[str] = Field(None, description="Google Maps place ID if available")
    checkin: Optional[str] = Field(None, description="Check-in date (YYYY-MM-DD)")
    checkout: Optional[str] = Field(None, description="Check-out date (YYYY-MM-DD)")
    adults: int = Field(1, ge=1, description="Number of adult guests")
    children: int = Field(0, ge=0, description="Number of children")
    infants: int = Field(0, ge=0, description="Number of infants")
    pets: int = Field(0, ge=0, description="Number of pets")
    minPrice: Optional[int] = Field(None, ge=0, description="Minimum nightly price filter")
    maxPrice: Optional[int] = Field(None, ge=0, description="Maximum nightly price filter")
    cursor: Optional[str] = Field(None, description="Pagination cursor from previous response")


@router.get("/")
def health():
    return {"status": "Airbnb agent running"}


@router.post("/airbnb_search")
def airbnb_search(request: AirbnbSearchRequest):
    restult = {"result": service.run_airbnb(request.destination)}
    return restult
