# /home/inseong/trip-a2a-project/master-agent/fast_api/service/service.py

import logging
import os
import uuid
from typing import Any, Dict, Optional, Union

import requests
from requests import Response

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("master_agent.service")

AIRBNB_AGENT_URL = os.getenv(
    "AIRBNB_AGENT_URL", "http://airbnb-agent:6000/process"
)
AIRBNB_AGENT_TIMEOUT = float(os.getenv("AIRBNB_AGENT_TIMEOUT", "30.0"))


class AirbnbAgentError(Exception):
    """에어비앤비 에이전트 응답이 예상과 다를 때 발생하는 예외."""


def _build_airbnb_payload(
    trip_request: Union[str, Dict[str, Any]]
) -> Dict[str, Any]:
    """에어비앤비 에이전트로 전송할 페이로드를 표준화한다."""
    if isinstance(trip_request, dict):
        return trip_request

    if isinstance(trip_request, str):
        return {"query": trip_request}

    raise TypeError(
        "trip_request는 str 또는 dict 이어야 합니다 "
        f"(현재 타입: {type(trip_request).__name__})"
    )


def _parse_airbnb_response(raw: Any) -> Dict[str, Any]:
    """에어비앤비 에이전트 응답을 검증하고 필요한 정보만 추출한다."""
    if not isinstance(raw, dict):
        raise AirbnbAgentError(
            "에어비앤비 에이전트가 JSON 객체가 아닌 형식을 반환했습니다 "
            f"(타입: {type(raw).__name__})"
        )

    status = raw.get("status")
    if status is None:
        raise AirbnbAgentError("에어비앤비 에이전트 응답에 'status' 필드가 없습니다.")

    if status not in {"success", "ok"}:
        error_payload = raw.get("error") or raw.get("message") or raw
        raise AirbnbAgentError(
            f"에어비앤비 에이전트가 실패 상태를 보고했습니다: {error_payload}"
        )

    data = raw.get("data") or raw.get("results")
    if data is None:
        raise AirbnbAgentError("에어비앤비 에이전트 응답에 'data' 페이로드가 없습니다.")

    listings = data.get("listings") or data.get("homes") or []
    summary = data.get("summary")
    currency = data.get("currency") or data.get("pricing", {}).get("currency")

    parsed: Dict[str, Any] = {
        "status": "success",
        "listings": listings,
        "summary": summary,
        "currency": currency,
        "raw": raw,
    }

    if "insights" in data:
        parsed["insights"] = data["insights"]

    return parsed


def _perform_airbnb_request(
    payload: Dict[str, Any], correlation_id: str
) -> Response:
    """에어비앤비 에이전트에 HTTP 요청을 전송한다."""
    return requests.post(
        AIRBNB_AGENT_URL,
        json=payload,
        headers={"X-Request-ID": correlation_id},
        timeout=AIRBNB_AGENT_TIMEOUT,
    )


def call_airbnb(
    trip_request: Union[str, Dict[str, Any]],
    correlation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """에어비앤비 에이전트를 호출하고 정규화된 응답을 반환한다."""
    correlation_id = correlation_id or str(uuid.uuid4())
    payload = _build_airbnb_payload(trip_request)
    logger.info(
        "에어비앤비 에이전트 호출 시작 (correlation_id=%s, payload=%s)",
        correlation_id,
        payload,
    )

    try:
        response = _perform_airbnb_request(payload, correlation_id)
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        logger.error(
            "에어비앤비 에이전트 호출 중 네트워크 오류 발생 "
            "(correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        return {
            "status": "error",
            "code": "network_error",
            "message": "에어비앤비 에이전트를 호출하는 중 네트워크 오류가 발생했습니다.",
            "correlation_id": correlation_id,
        }

    try:
        raw = response.json()
    except ValueError as exc:
        logger.error(
            "에어비앤비 에이전트 응답 JSON 파싱 실패 "
            "(correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        return {
            "status": "error",
            "code": "invalid_json",
            "message": "에어비앤비 에이전트가 올바르지 않은 JSON을 반환했습니다.",
            "correlation_id": correlation_id,
            "raw": response.text,
        }

    try:
        parsed = _parse_airbnb_response(raw)
    except AirbnbAgentError as exc:
        logger.error(
            "에어비앤비 에이전트 응답 검증 실패 "
            "(correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        return {
            "status": "error",
            "code": "invalid_payload",
            "message": str(exc),
            "correlation_id": correlation_id,
            "raw": raw,
        }

    logger.info(
        "에어비앤비 에이전트 호출 성공 "
        "(correlation_id=%s, listing_count=%d)",
        correlation_id,
        len(parsed.get("listings") or []),
    )

    return {
        "status": "success",
        "message": "숙소 정보를 성공적으로 조회했습니다.",
        "listings": parsed.get("listings"),
        "summary": parsed.get("summary"),
        "currency": parsed.get("currency"),
        "insights": parsed.get("insights"),
        "correlation_id": correlation_id,
        "raw": parsed.get("raw"),
    }


def create_action_plan(
    trip_request: Dict[str, Any],
    correlation_id: Optional[str] = None,
) -> Dict[str, Any]:
    """여행 요청을 기반으로 간단한 액션 플랜을 생성한다."""
    correlation_id = correlation_id or str(uuid.uuid4())

    airbnb_payload = {
        "destination": trip_request.get("destination"),
        "check_in": trip_request.get("check_in"),
        "check_out": trip_request.get("check_out"),
        "guests": trip_request.get("guests"),
        "budget": trip_request.get("budget"),
        "notes": trip_request.get("notes"),
    }

    airbnb_result = call_airbnb(airbnb_payload, correlation_id)
    if airbnb_result.get("status") != "success":
        return {
            "status": "error",
            "code": "lodging_unavailable",
            "message": "숙소 정보를 불러오지 못해 액션 플랜을 생성할 수 없습니다.",
            "correlation_id": correlation_id,
            "airbnb": airbnb_result,
        }

    return {
        "status": "success",
        "message": "여행 액션 플랜을 생성했습니다.",
        "correlation_id": correlation_id,
        "plan": {
            "lodging_options": airbnb_result.get("listings"),
            "lodging_summary": airbnb_result.get("summary"),
            "currency": airbnb_result.get("currency"),
        },
        "sources": {
            "airbnb": airbnb_result,
        },
    }

