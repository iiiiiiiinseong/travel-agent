"""Content-Agent와 HTTP 통신을 담당하는 클라이언트."""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, Optional

import requests


logger = logging.getLogger("master_agent.content_client")

CONTENT_AGENT_URL = os.getenv("CONTENT_AGENT_URL")


def _build_party_payload(trip_request: Dict[str, Any]) -> Dict[str, int]:
    return {
        "adults": int(trip_request.get("adults", 1) or 0),
        "children": int(trip_request.get("children", 0) or 0),
        "infants": int(trip_request.get("infants", 0) or 0),
        "seniors": int(trip_request.get("seniors", 0) or 0),
        "pets": int(trip_request.get("pets", 0) or 0),
    }


def _build_content_payload(
    trip_request: Dict[str, Any],
    action_plan: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    notes = trip_request.get("notes")
    if action_plan:
        plan_notes = action_plan.get("notes") or action_plan.get("summary")
        if plan_notes:
            notes = f"{notes}\n{plan_notes}" if notes else plan_notes

    payload: Dict[str, Any] = {
        "destination": trip_request.get("destination"),
        "start_date": trip_request.get("checkin"),
        "end_date": trip_request.get("checkout"),
        "budget_min": trip_request.get("min_price"),
        "budget_max": trip_request.get("max_price"),
        "interests": trip_request.get("interests") or [],
        "notes": notes,
        "party": _build_party_payload(trip_request),
    }
    return payload


def call_content_agent(
    trip_request: Dict[str, Any],
    action_plan: Optional[Dict[str, Any]],
    correlation_id: str,
) -> Optional[Dict[str, Any]]:
    if not CONTENT_AGENT_URL:
        logger.warning("CONTENT_AGENT_URL이 설정되지 않아 콘텐츠 수집을 건너뜁니다.")
        return None

    payload = _build_content_payload(trip_request, action_plan)
    logger.info("콘텐츠 에이전트 호출 (cid=%s, payload=%s)", correlation_id, payload)
    started_at = time.perf_counter()

    try:
        response = requests.post(
            CONTENT_AGENT_URL,
            json=payload,
            headers={"X-Request-ID": correlation_id},
        )
        response.raise_for_status()
    except requests.exceptions.RequestException as exc:
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        logger.error("콘텐츠 에이전트 요청 실패 (cid=%s, duration_ms=%d): %s", correlation_id, duration_ms, exc)
        return None

    try:
        data = response.json()
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        logger.info(
            "콘텐츠 에이전트 응답 수신 (cid=%s, status=%d, duration_ms=%d)",
            correlation_id,
            response.status_code,
            duration_ms,
        )
        logger.debug("콘텐츠 에이전트 응답 (cid=%s): %s", correlation_id, data)
        recommendations = data.get("recommendations") or []
        research = data.get("research") or []
        metadata = data.get("metadata") or {}
        logger.info(
            "콘텐츠 추천 요약 (cid=%s): recommendations=%d research_notes=%d status=%s",
            correlation_id,
            len(recommendations),
            len(research),
            data.get("status"),
        )
        if metadata:
            tool_usage = metadata.get("tool_usage") or []
            metrics_text = ", ".join(
                f"{usage.get('tool')}" for usage in tool_usage if isinstance(usage, dict)
            )
            logger.info(
                "콘텐츠 메타데이터 (cid=%s): filters=%s tools=%s",
                correlation_id,
                metadata.get("filters"),
                metrics_text or "none",
            )
        top_items = [item.get("name") for item in recommendations[:3] if isinstance(item, dict)]
        if top_items:
            suffix = " ..." if len(recommendations) > 3 else ""
            logger.info("콘텐츠 주요 추천 (cid=%s): %s%s", correlation_id, ", ".join(top_items), suffix)
        return data
    except ValueError as exc:
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        logger.error(
            "콘텐츠 에이전트 JSON 파싱 실패 (cid=%s, duration_ms=%d): %s",
            correlation_id,
            duration_ms,
            exc,
        )
        logger.debug("Raw response text: %s", response.text)
        return None


__all__ = ["call_content_agent"]
