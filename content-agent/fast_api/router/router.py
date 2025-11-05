from typing import Awaitable, Callable, Optional, TypeVar

from fastapi import APIRouter, Header, HTTPException

from fast_api.service.content import refine_content, search_content
from fast_api.service.schemas import (
    ContentRefineRequest,
    ContentSearchRequest,
    ContentSearchResponse,
)


router = APIRouter()

RequestT = TypeVar("RequestT", ContentSearchRequest, ContentRefineRequest)


async def _execute_request(
    handler: Callable[[RequestT], Awaitable[ContentSearchResponse]],
    request: RequestT,
    correlation_id: Optional[str],
) -> ContentSearchResponse:
    """공통 예외 처리 및 correlation-id 주입."""

    normalized_request = request.with_correlation_id(correlation_id)
    try:
        return await handler(normalized_request)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/")
def health() -> dict[str, str]:
    return {"status": "content-agent running"}


@router.post("/content/search", summary="여행 콘텐츠 검색", response_model=ContentSearchResponse)
async def content_search(
    request: ContentSearchRequest,
    x_request_id: Optional[str] = Header(None, alias="X-Request-ID"),
) -> ContentSearchResponse:
    return await _execute_request(search_content, request, x_request_id)


@router.post("/content/refine", summary="사용자 피드백 기반 콘텐츠 재검색", response_model=ContentSearchResponse)
async def content_refine(
    request: ContentRefineRequest,
    x_request_id: Optional[str] = Header(None, alias="X-Request-ID"),
) -> ContentSearchResponse:
    return await _execute_request(refine_content, request, x_request_id)
