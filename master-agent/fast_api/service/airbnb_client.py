"""Airbnb 에이전트와 통신하기 위한 HTTP 클라이언트 유틸리티."""

from __future__ import annotations

import json
import logging
import os
import uuid
from typing import Any, Dict, List, Optional, Union

import requests
from pydantic import ValidationError

from .models import AirbnbResult


logger = logging.getLogger("master_agent.airbnb")

AIRBNB_AGENT_URL = os.getenv("AIRBNB_AGENT_URL")


def _build_airbnb_payload(trip_request: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(trip_request, dict):
        return trip_request
    if isinstance(trip_request, str):
        return {"query": trip_request}
    raise TypeError("trip_request는 str 또는 dict 이어야 합니다.")


def _perform_airbnb_request(payload: Dict[str, Any], correlation_id: str) -> requests.Response:
    if not AIRBNB_AGENT_URL:
        raise RuntimeError("AIRBNB_AGENT_URL 환경변수가 정의되어 있지 않습니다.")
    return requests.post(
        AIRBNB_AGENT_URL,
        json=payload,
        headers={"X-Request-ID": correlation_id},
    )


def _normalize_listing(item: Dict[str, Any]) -> Dict[str, str]:
    def _clean(value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    return {
        "name": _clean(item.get("name")),
        "price": _clean(item.get("price")),
        "duration": _clean(item.get("duration")),
        "location": _clean(item.get("location")),
        "url": _clean(item.get("url")),
    }


def _normalize_airbnb_response(raw: Any) -> Dict[str, Any]:
    listings: Any = []
    note: Optional[str] = None

    if isinstance(raw, list):
        listings = raw
    elif isinstance(raw, dict):
        listings = raw.get("result")
        if not listings:
            listings = raw.get("listings")
        if isinstance(listings, dict):
            listings = list(listings.values())
        note_value = raw.get("note") or raw.get("summary")
        if isinstance(note_value, str):
            note = note_value
    else:
        listings = []

    normalized_listings: List[Dict[str, str]] = []
    if isinstance(listings, list):
        for item in listings:
            if isinstance(item, dict):
                normalized_listings.append(_normalize_listing(item))

    return {"result": normalized_listings, "note": note}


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
        normalized = _normalize_airbnb_response(raw)
        parsed = AirbnbResult(**normalized)
        logger.info("에어비앤비 에이전트 응답 수신 (cid=%s, listings=%d)", correlation_id, len(parsed.result))
        return parsed
    except ValidationError as exc:
        logger.error("에어비앤비 응답 스키마 검증 실패 (cid=%s): %s", correlation_id, exc)
        logger.debug("Raw Airbnb response: %s", json.dumps(raw, ensure_ascii=False))
        return None
