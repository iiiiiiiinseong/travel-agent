"""Airbnb 에이전트와 통신하기 위한 HTTP 클라이언트 유틸리티."""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any, Dict, Optional, Union

import requests
from pydantic import ValidationError

from .models import AirbnbResult


logger = logging.getLogger("master_agent.airbnb")

AIRBNB_AGENT_URL = os.getenv("AIRBNB_AGENT_URL", "http://airbnb-agent-is:6000/airbnb_search")
AIRBNB_AGENT_TIMEOUT = float(os.getenv("AIRBNB_AGENT_TIMEOUT", "30.0"))


def _build_airbnb_payload(trip_request: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(trip_request, dict):
        return trip_request
    if isinstance(trip_request, str):
        return {"query": trip_request}
    raise TypeError("trip_request는 str 또는 dict 이어야 합니다.")


def _perform_airbnb_request(payload: Dict[str, Any], correlation_id: str) -> requests.Response:
    return requests.post(
        AIRBNB_AGENT_URL,
        json=payload,
        headers={"X-Request-ID": correlation_id},
        timeout=AIRBNB_AGENT_TIMEOUT,
    )


def call_airbnb(
    trip_request: Union[str, Dict[str, Any]],
    correlation_id: Optional[str] = None,
) -> Optional[AirbnbResult]:
    correlation_id = correlation_id or str(uuid.uuid4())
    payload = _build_airbnb_payload(trip_request)
    logger.info("에어비앤비 에이전트 호출 시작 (correlation_id=%s, payload=%s)", correlation_id, payload)

    try:
        response = _perform_airbnb_request(payload, correlation_id)
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        logger.error("에어비앤비 에이전트 네트워크 오류 (cid=%s): %s", correlation_id, exc)
        return None

    try:
        raw = response.json()
    except ValueError as exc:
        logger.error("에어비앤비 응답 JSON 파싱 실패 (cid=%s): %s", correlation_id, exc)
        logger.debug("Raw response text: %s", response.text)
        return None

    try:
        parsed = AirbnbResult(**raw)
        logger.info("에어비앤비 에이전트 응답 수신 (cid=%s, listings=%d)", correlation_id, len(parsed.result))
        return parsed
    except ValidationError as exc:
        logger.error("에어비앤비 응답 스키마 검증 실패 (cid=%s): %s", correlation_id, exc)
        logger.debug("Raw Airbnb response: %s", json.dumps(raw, ensure_ascii=False))
        return None
