"""마스터 에이전트의 핵심 오케스트레이션 파이프라인 구현."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse

from starlette.concurrency import run_in_threadpool

from .airbnb_client import call_airbnb
from .content_client import call_content_agent
from .llm import (
    LLMInvocationError,
    generate_action_plan,
    generate_travel_itinerary,
    review_plan,
)
from .models import (
    AirbnbListing,
    AirbnbResult,
    TravelPlanSection,
    TravelReport,
    PlanRetryStage,
    USER_ACTION_OPTIONS,
)
from .storage import (
    append_feedback,
    create_plan_record,
    get_plan_record,
    get_plan_status as storage_get_plan_status,
    record_plan_history,
    require_plan_record,
    set_current_stage,
    update_stage_metrics,
)
from .timeline import StageTimeline
from .utils import current_timestamp


logger = logging.getLogger("master_agent.service")

logging.basicConfig(level=logging.INFO)


def _resolve_user_action(user_action: Optional[str]) -> Optional[str]:
    if user_action is None:
        return None
    normalized = user_action.strip().lower()
    if normalized not in USER_ACTION_OPTIONS:
        raise ValueError(
            f"지원하지 않는 사용자 액션입니다: {user_action}. "
            f"사용 가능 옵션: {', '.join(USER_ACTION_OPTIONS.keys())}"
        )
    return USER_ACTION_OPTIONS[normalized]["stage"]


def _normalize_stage(stage: Optional[str]) -> Optional[PlanRetryStage]:
    if stage is None:
        return None
    normalized = stage.strip().lower()
    valid: Dict[str, PlanRetryStage] = {
        "full": "full",
        "action_plan": "action_plan",
        "content": "content",
        "lodging": "lodging",
        "itinerary": "itinerary",
        "review": "review",
    }
    if normalized not in valid:
        raise ValueError(
            f"지원하지 않는 단계입니다: {stage}. "
            "사용 가능 단계: full, action_plan, lodging, itinerary, review"
        )
    return valid[normalized]


def _attach_available_actions(payload: Dict[str, Any]) -> Dict[str, Any]:
    metadata = payload.setdefault("metadata", {})
    metadata["available_actions"] = USER_ACTION_OPTIONS
    return payload


def _attach_user_note(payload: Dict[str, Any], note_text: Optional[str]) -> Dict[str, Any]:
    if note_text:
        metadata = payload.setdefault("metadata", {})
        metadata["user_note"] = note_text
    return payload


def _ensure_content_result(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not raw:
        return {
            "status": "empty",
            "summary": "콘텐츠 결과를 확보하지 못했습니다.",
            "research": [],
            "recommendations": [],
            "metadata": {
                "generated_at": current_timestamp(),
                "filters": {},
                "tool_usage": [],
            },
        }

    content = copy.deepcopy(raw)
    content.setdefault("status", "success")
    content.setdefault("summary", "")
    content.setdefault("research", [])
    content.setdefault("recommendations", [])
    metadata = content.setdefault("metadata", {})
    metadata.setdefault("generated_at", current_timestamp())
    metadata.setdefault("filters", {})
    metadata.setdefault("tool_usage", [])
    destination = metadata.get("filters", {}).get("destination")

    def _clean_str(value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return str(value).strip() or None

    def _as_list(value: Any) -> List[str]:
        if not value:
            return []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            parts = [part.strip() for part in value.split(",") if part.strip()]
            return parts if parts else [value.strip()]
        return [str(value).strip()]

    def _coerce_float(value: Any) -> Optional[float]:
        if value is None or value == "":
            return None
        try:
            return float(str(value).replace(",", ""))
        except (ValueError, TypeError):
            return None

    def _coerce_int(value: Any) -> Optional[int]:
        if value is None or value == "":
            return None
        try:
            cleaned = str(value).replace(",", "")
            return int(float(cleaned))
        except (ValueError, TypeError):
            return None

    def _normalize_recommendations(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        normalized: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            entry = copy.deepcopy(item)
            place_id = _clean_str(entry.get("id") or entry.get("place_id"))
            original_url = _clean_str(entry.get("url"))
            map_url = _clean_str(
                entry.get("map_url")
                or entry.get("google_maps_url")
                or entry.get("google_map_url")
                or entry.get("maps_url")
                or entry.get("google_maps_place_url")
                or entry.get("place_url")
            )

            detail_url = None
            if original_url:
                domain = urlparse(original_url).netloc.lower()
                if domain and "google" not in domain:
                    detail_url = original_url
                else:
                    map_url = map_url or original_url

            if not map_url and place_id:
                map_url = f"https://www.google.com/maps/place/?q=place_id:{place_id}"
            if not map_url:
                name = _clean_str(entry.get("name"))
                if name:
                    query = f"{name} {destination}" if destination else name
                    map_url = f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"

            entry["url"] = detail_url or map_url
            entry["map_url"] = map_url

            entry["highlights"] = _as_list(entry.get("highlights"))
            entry["tags"] = _as_list(entry.get("tags"))
            entry["signature_menu"] = _as_list(entry.get("signature_menu"))
            entry["price_range"] = _clean_str(entry.get("price_range"))
            entry["average_spend"] = _clean_str(entry.get("average_spend") or entry.get("average_price"))
            entry["tips"] = _clean_str(entry.get("tips"))
            entry["rating"] = _coerce_float(entry.get("rating"))
            entry["review_count"] = _coerce_int(entry.get("review_count"))
            normalized.append(entry)
        return normalized

    recommendations = content.get("recommendations", [])
    if isinstance(recommendations, list):
        normalized = _normalize_recommendations(recommendations)
        content["recommendations"] = normalized
        content.setdefault("primary_items", normalized[:4])
        content.setdefault("alternative_items", normalized[4:8])
        if normalized:
            sample_urls = [item.get("map_url") or item.get("url") for item in normalized[:3]]
            logger.info("콘텐츠 추천 지도 URL 샘플: %s", sample_urls)
    return content


async def _run_content_stage(
    trip_request: Dict[str, Any],
    action_plan: Dict[str, Any],
    correlation_id: str,
    record: Dict[str, Any],
    timeline: StageTimeline,
    *,
    update_current_stage: bool = True,
) -> Tuple[Dict[str, Any], str, Optional[str]]:
    timeline.start("content")
    if update_current_stage:
        set_current_stage(record, "content")
    update_stage_metrics(record, timeline)

    raw_result = await run_in_threadpool(call_content_agent, trip_request, action_plan, correlation_id)
    content_result = _ensure_content_result(raw_result)

    status = content_result.get("status", "success")
    recommendations = content_result.get("recommendations", [])
    summary_text = content_result.get("summary") or None

    if raw_result is None:
        stage_status = "error"
        message = "콘텐츠 정보를 불러오지 못했습니다."
    elif status == "error":
        stage_status = "error"
        message = summary_text or "콘텐츠 수집 중 오류가 발생했습니다."
    elif status in {"empty", "partial"}:
        stage_status = "partial"
        message = summary_text or "일부 콘텐츠만 확보했습니다."
    else:
        stage_status = "success" if recommendations else "partial"
        message = summary_text or ("추천 결과가 없습니다." if not recommendations else None)

    if not message and summary_text:
        message = summary_text

    timeline.end("content", stage_status, message)
    update_stage_metrics(record, timeline)
    record["content_result"] = content_result
    return content_result, stage_status, message


async def _assemble_final_plan(
    trip_request: Dict[str, Any],
    action_plan: Dict[str, Any],
    content_result: Dict[str, Any],
    airbnb_result,
    correlation_id: str,
    plan_id: str,
    record: Dict[str, Any],
    started_at: float,
    timeline: StageTimeline,
) -> Dict[str, Any]:
    content_result = _ensure_content_result(content_result)
    summary = f"{trip_request.get('destination', '여행지')} 숙소 추천 결과입니다."
    lodging_section = TravelPlanSection(
        summary=f"총 {len(airbnb_result.result)}건",
        listings=airbnb_result.result,
        note=airbnb_result.note,
    )

    timeline.start("itinerary")
    set_current_stage(record, "itinerary")
    update_stage_metrics(record, timeline)
    try:
        itinerary_markdown = await generate_travel_itinerary(
            trip_request, airbnb_result, action_plan, content_result, correlation_id
        )
    except LLMInvocationError as exc:
        logger.error("여행 일정 패키징 실패 (correlation_id=%s, error=%s)", correlation_id, exc)
        duration_ms = int((time.time() - started_at) * 1000)
        timeline.end("itinerary", "error", str(exc))
        update_stage_metrics(record, timeline)
        response = {
            "status": "error",
            "message": "여행 일정 패키징에 실패했습니다.",
            "correlation_id": correlation_id,
            "plan_id": plan_id,
            "review": {
                "status": "needs_revision",
                "summary": "여행 일정 작성 오류",
                "warnings": [str(exc)],
                "next_actions": ["LLM 호출 로그를 확인하고 재시도하십시오."],
            },
            "metadata": {
                "generated_at": current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "content": content_result,
            "action_plan_raw": action_plan,
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        record_plan_history(record, response)
        return response

    timeline.end("itinerary", "success")
    update_stage_metrics(record, timeline)

    report = TravelReport(
        summary=summary,
        lodging=lodging_section,
        itinerary_markdown=itinerary_markdown,
    )

    timeline.start("review")
    set_current_stage(record, "review")
    update_stage_metrics(record, timeline)
    try:
        review = await review_plan(report, correlation_id)
    except LLMInvocationError as exc:
        logger.error("여행 플랜 리뷰 실패 (correlation_id=%s, error=%s)", correlation_id, exc)
        review = {
            "status": "needs_revision",
            "summary": "리뷰 단계에서 오류가 발생했습니다.",
            "warnings": [str(exc)],
            "next_actions": ["LLM 리뷰 프롬프트를 점검하고 재실행하십시오."],
        }
        timeline.end("review", "error", str(exc))
        update_stage_metrics(record, timeline)
    else:
        timeline.end("review", "success")
        update_stage_metrics(record, timeline)

    duration_ms = int((time.time() - started_at) * 1000)
    timeline.start("finalize")
    set_current_stage(record, "finalize")
    update_stage_metrics(record, timeline)
    overall_status = "success" if review.get("status") == "approved" else "needs_revision"
    response = {
        "status": overall_status,
        "message": review.get("summary", summary),
        "correlation_id": correlation_id,
        "plan_id": plan_id,
        "plan": {
            "summary": report.summary,
            "lodging": {
                "summary": report.lodging.summary,
                "note": report.lodging.note,
                "listings": [listing.dict() for listing in report.lodging.listings],
            },
            "itinerary_markdown": itinerary_markdown,
            "content": content_result,
        },
        "review": review,
        "metadata": {
            "generated_at": current_timestamp(),
            "duration_ms": duration_ms,
            "stage_metrics": timeline.to_response(),
        },
        "content": content_result,
        "action_plan_raw": action_plan,
        "original_request": copy.deepcopy(trip_request),
    }

    timeline.end("finalize", "success")
    update_stage_metrics(record, timeline)
    set_current_stage(record, "complete")
    response["metadata"]["stage_metrics"] = timeline.to_response()
    response = _attach_available_actions(response)
    record_plan_history(record, response)
    return response


async def orchestrate_plan(
    trip_request: Dict[str, Any],
    correlation_id: Optional[str] = None,
    plan_id: Optional[str] = None,
) -> Dict[str, Any]:
    plan_id = plan_id or str(uuid.uuid4())
    correlation_id = correlation_id or str(uuid.uuid4())
    started_at = time.time()

    logger.info(
        "여행 플랜 오케스트레이션 시작 (correlation_id=%s, plan_id=%s, request=%s)",
        correlation_id,
        plan_id,
        trip_request,
    )

    timeline = StageTimeline()

    record = get_plan_record(plan_id)
    if record is None:
        record = create_plan_record(plan_id, correlation_id, trip_request)
    else:
        record["request"] = copy.deepcopy(trip_request)
        record["correlation_id"] = correlation_id
        record["updated_at"] = current_timestamp()

    timeline.start("action_plan")
    set_current_stage(record, "action_plan")
    update_stage_metrics(record, timeline)
    try:
        action_plan = await generate_action_plan(trip_request, correlation_id)
    except LLMInvocationError as exc:
        logger.error(
            "액션 플랜 생성 실패 (correlation_id=%s, plan_id=%s, error=%s)",
            correlation_id,
            plan_id,
            exc,
        )
        duration_ms = int((time.time() - started_at) * 1000)
        timeline.end("action_plan", "error", str(exc))
        update_stage_metrics(record, timeline)
        response = {
            "status": "error",
            "message": "LLM 액션 플랜 생성에 실패했습니다.",
            "correlation_id": correlation_id,
            "plan_id": plan_id,
            "review": {
                "status": "needs_revision",
                "summary": "액션 플랜 생성 오류",
                "warnings": [str(exc)],
                "next_actions": ["프롬프트와 입력 데이터를 확인한 뒤 다시 시도하세요."],
            },
            "metadata": {
                "generated_at": current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        record_plan_history(record, response)
        return response

    timeline.end("action_plan", "success")
    update_stage_metrics(record, timeline)
    record["action_plan"] = copy.deepcopy(action_plan)

    set_current_stage(record, "agents")
    timeline.start("agents")
    update_stage_metrics(record, timeline)

    content_task = asyncio.create_task(
        _run_content_stage(
            trip_request,
            action_plan,
            correlation_id,
            record,
            timeline,
            update_current_stage=False,
        )
    )
    lodging_task = asyncio.create_task(
        _run_lodging_stage(
            action_plan,
            correlation_id,
            record,
            timeline,
            update_current_stage=False,
        )
    )

    content_result, content_status, content_message = await content_task
    airbnb_result, lodging_status, lodging_message = await lodging_task

    agent_messages = [msg for msg in (content_message, lodging_message) if msg]
    if lodging_status == "error" and content_status == "error":
        agents_status = "error"
    elif lodging_status == "success" and content_status == "success":
        agents_status = "success"
    else:
        agents_status = "partial"

    if agents_status in {"partial", "error"} and not agent_messages:
        agent_messages.append("일부 에이전트 작업이 완료되지 않았습니다.")

    timeline.end("agents", agents_status, "; ".join(agent_messages) if agent_messages else None)
    update_stage_metrics(record, timeline)

    if airbnb_result is None:
        logger.error(
            "숙소 결과를 가져오지 못했습니다. (correlation_id=%s, plan_id=%s)",
            correlation_id,
            plan_id,
        )
        duration_ms = int((time.time() - started_at) * 1000)
        response = {
            "status": "error",
            "message": "숙소 정보를 불러오지 못했습니다.",
            "correlation_id": correlation_id,
            "plan_id": plan_id,
            "review": {
                "status": "needs_revision",
                "summary": "숙소 검색 실패",
                "warnings": ["에어비앤비 에이전트가 유효한 응답을 반환하지 않았습니다."],
                "next_actions": ["에이전트 로그를 확인한 뒤 다시 호출하세요."],
            },
            "metadata": {
                "generated_at": current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "content": content_result,
            "action_plan_raw": action_plan,
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        record_plan_history(record, response)
        return response

    return await _assemble_final_plan(
        trip_request,
        action_plan,
        content_result,
        airbnb_result,
        correlation_id,
        plan_id,
        record,
        started_at,
        timeline,
    )


async def rerun_plan(
    plan_id: str,
    stage: PlanRetryStage = "full",
    correlation_id: Optional[str] = None,
    user_action: Optional[str] = None,
    user_note: Optional[str] = None,
) -> Dict[str, Any]:
    stage_value = _normalize_stage(stage)

    record = require_plan_record(plan_id)
    correlation_id = correlation_id or str(uuid.uuid4())
    record["correlation_id"] = correlation_id
    record["updated_at"] = current_timestamp()

    trip_request = copy.deepcopy(record.get("request", {}))
    if not trip_request:
        raise ValueError(f"plan_id={plan_id} 에 저장된 원본 요청이 없습니다.")

    note_text = (user_note or "").strip()
    if note_text:
        existing_note = trip_request.get("notes") or ""
        separator = "\n\n" if existing_note else ""
        trip_request["notes"] = f"{existing_note}{separator}사용자 재요청: {note_text}"
        record["request"] = copy.deepcopy(trip_request)

    resolved_from_action = _resolve_user_action(user_action)
    if resolved_from_action is not None:
        stage_value = _normalize_stage(resolved_from_action)

    if stage_value in {"full", "action_plan"}:
        response = await orchestrate_plan(
            trip_request,
            correlation_id=correlation_id,
            plan_id=plan_id,
        )
        return _attach_user_note(response, note_text)

    started_at = time.time()
    timeline = StageTimeline()

    if stage_value == "content":
        action_plan = record.get("action_plan")
        if action_plan is None:
            response = await orchestrate_plan(
                trip_request,
                correlation_id=correlation_id,
                plan_id=plan_id,
            )
            return _attach_user_note(response, note_text)

        content_result, _, _ = await _run_content_stage(
            trip_request,
            action_plan,
            correlation_id,
            record,
            timeline,
            update_current_stage=True,
        )
        airbnb_snapshot = record.get("airbnb_result")
        if airbnb_snapshot is None:
            return await rerun_plan(plan_id, "lodging", correlation_id)

        airbnb_result = AirbnbResult(**airbnb_snapshot)
        response = await _assemble_final_plan(
            trip_request,
            action_plan,
            content_result,
            airbnb_result,
            correlation_id,
            plan_id,
            record,
            started_at,
            timeline,
        )
        return _attach_user_note(response, note_text)

    if stage_value == "lodging":
        action_plan = record.get("action_plan")
        regenerate_plan = action_plan is None or bool(note_text)
        if regenerate_plan:
            timeline.start("action_plan")
            set_current_stage(record, "action_plan")
            update_stage_metrics(record, timeline)
            action_plan = await generate_action_plan(trip_request, correlation_id)
            timeline.end("action_plan", "success")
            update_stage_metrics(record, timeline)
            record["action_plan"] = copy.deepcopy(action_plan)

        content_snapshot = record.get("content_result")
        if content_snapshot is None:
            content_result, _, _ = await _run_content_stage(
                trip_request,
                action_plan,
                correlation_id,
                record,
                timeline,
                update_current_stage=True,
            )
        else:
            content_result = _ensure_content_result(content_snapshot)

        airbnb_result, lodging_status, lodging_message = await _run_lodging_stage(
            action_plan,
            correlation_id,
            record,
            timeline,
            update_current_stage=True,
        )
        if airbnb_result is None:
            logger.error("재실행 중 숙소 결과를 가져오지 못했습니다. (plan_id=%s)", plan_id)
            duration_ms = int((time.time() - started_at) * 1000)
            response = {
                "status": "error",
                "message": lodging_message or "숙소 정보를 불러오지 못했습니다.",
                "correlation_id": correlation_id,
                "plan_id": plan_id,
                "review": {
                    "status": "needs_revision",
                    "summary": "숙소 검색 실패",
                    "warnings": ["에어비앤비 에이전트가 유효한 응답을 반환하지 않았습니다."],
                    "next_actions": ["에이전트 로그를 확인한 뒤 다시 호출하세요."],
                },
                "metadata": {
                    "generated_at": current_timestamp(),
                    "duration_ms": duration_ms,
                    "stage_metrics": timeline.to_response(),
                },
                "content": content_result,
                "action_plan_raw": action_plan,
                "original_request": copy.deepcopy(trip_request),
            }
            response = _attach_available_actions(response)
            response = _attach_user_note(response, note_text)
            record_plan_history(record, response)
            return response

        timeline.end("lodging", "success")
        update_stage_metrics(record, timeline)
        record["airbnb_result"] = airbnb_result.dict()

        response = await _assemble_final_plan(
            trip_request,
            action_plan,
            content_result,
            airbnb_result,
            correlation_id,
            plan_id,
            record,
            started_at,
            timeline,
        )
        return _attach_user_note(response, note_text)

    if stage_value == "itinerary":
        action_plan = record.get("action_plan")
        airbnb_snapshot = record.get("airbnb_result")
        if action_plan is None or airbnb_snapshot is None:
            return await rerun_plan(plan_id, "lodging", correlation_id)

        airbnb_result = AirbnbResult(**airbnb_snapshot)
        return await _assemble_final_plan(
            trip_request,
            action_plan,
            _ensure_content_result(record.get("content_result")),
            airbnb_result,
            correlation_id,
            plan_id,
            record,
            started_at,
            StageTimeline(),
        )

    if stage_value == "review":
        last_response = record.get("last_response")
        if not last_response or "plan" not in last_response:
            return await rerun_plan(plan_id, "itinerary", correlation_id)

        timeline.start("review")
        set_current_stage(record, "review")
        update_stage_metrics(record, timeline)
        plan_section = last_response.get("plan", {})
        lodging_data = plan_section.get("lodging", {})
        listings = [AirbnbListing(**item) for item in lodging_data.get("listings", [])]
        lodging_section = TravelPlanSection(
            summary=lodging_data.get("summary", ""),
            listings=listings,
            note=lodging_data.get("note"),
        )
        report = TravelReport(
            summary=plan_section.get("summary", ""),
            lodging=lodging_section,
            itinerary_markdown=plan_section.get("itinerary_markdown", ""),
        )

        started_at = time.time()

        try:
            review = await review_plan(report, correlation_id)
        except LLMInvocationError as exc:
            logger.error("리뷰 재실행 실패 (plan_id=%s, error=%s)", plan_id, exc)
            duration_ms = int((time.time() - started_at) * 1000)
            timeline.end("review", "error", str(exc))
            update_stage_metrics(record, timeline)
            response = {
                "status": "error",
                "message": "여행 리뷰 재실행에 실패했습니다.",
                "correlation_id": correlation_id,
                "plan_id": plan_id,
                "review": {
                    "status": "needs_revision",
                    "summary": "리뷰 단계에서 오류가 발생했습니다.",
                    "warnings": [str(exc)],
                    "next_actions": ["LLM 리뷰 프롬프트를 점검하고 재실행하십시오."],
                },
                "metadata": {
                    "generated_at": current_timestamp(),
                    "duration_ms": duration_ms,
                    "stage_metrics": timeline.to_response(),
                },
                "plan": plan_section,
                "action_plan_raw": record.get("action_plan"),
                "original_request": copy.deepcopy(trip_request),
                "content": _ensure_content_result(record.get("content_result")),
            }
            response = _attach_available_actions(response)
            response = _attach_user_note(response, note_text)
            record_plan_history(record, response)
            return response

        duration_ms = int((time.time() - started_at) * 1000)
        timeline.end("review", "success")
        update_stage_metrics(record, timeline)
        timeline.start("finalize")
        set_current_stage(record, "finalize")
        update_stage_metrics(record, timeline)
        refreshed = json.loads(json.dumps(last_response, ensure_ascii=False))
        refreshed.update(
            {
                "status": "success" if review.get("status") == "approved" else "needs_revision",
                "message": review.get("summary", plan_section.get("summary", "")),
                "correlation_id": correlation_id,
                "plan_id": plan_id,
                "review": review,
            }
        )
        metadata = refreshed.setdefault("metadata", {})
        metadata.update(
            {
                "generated_at": current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            }
        )
        timeline.end("finalize", "success")
        update_stage_metrics(record, timeline)
        set_current_stage(record, "complete")
        refreshed = _attach_available_actions(refreshed)
        refreshed = _attach_user_note(refreshed, note_text)
        refreshed["content"] = _ensure_content_result(record.get("content_result"))
        record_plan_history(record, refreshed)
        return refreshed

    raise ValueError(f"지원하지 않는 단계입니다: {stage_value}")


async def submit_feedback(
    feedback: Dict[str, Any],
    correlation_id: Optional[str] = None,
) -> Dict[str, Any]:
    plan_id = feedback.get("plan_id")
    if not plan_id:
        raise ValueError("plan_id가 필요합니다.")

    record = require_plan_record(plan_id)
    user_action_key = feedback.get("user_action")
    action_meta: Optional[Dict[str, str]] = None
    if user_action_key:
        normalized_key = user_action_key.strip().lower()
        _resolve_user_action(normalized_key)  # 검증
        action_meta = USER_ACTION_OPTIONS[normalized_key]
        user_action_key = normalized_key

    entry = {
        "feedback_id": str(uuid.uuid4()),
        "submitted_at": current_timestamp(),
        "rating": feedback.get("rating"),
        "comment": feedback.get("comment"),
        "target_stage": feedback.get("target_stage"),
        "source": feedback.get("source", "user"),
        "notes": feedback.get("notes"),
    }

    if user_action_key:
        entry["user_action"] = user_action_key
        entry["action_stage"] = action_meta["stage"] if action_meta else None
        entry["action_label"] = action_meta["label"] if action_meta else None

    retrigger_stage_input = feedback.get("retrigger_stage")
    stage_to_run = None
    if retrigger_stage_input:
        stage_to_run = _normalize_stage(str(retrigger_stage_input))

    if stage_to_run is None and action_meta is not None:
        stage_to_run = _normalize_stage(action_meta["stage"])

    append_feedback(record, entry)

    response: Dict[str, Any] = {
        "status": "recorded",
        "plan_id": plan_id,
        "feedback": entry,
        "available_actions": USER_ACTION_OPTIONS,
    }

    if stage_to_run is not None:
        action_payload = {"stage": stage_to_run}
        if action_meta:
            action_payload.update(
                {
                    "label": action_meta["label"],
                    "description": action_meta["description"],
                }
            )
        response["retrigger"] = action_payload
        user_note_text = feedback.get("notes") or feedback.get("comment")
        rerun_result = await rerun_plan(
            plan_id,
            stage=stage_to_run,
            correlation_id=correlation_id,
            user_action=user_action_key,
            user_note=user_note_text,
        )
        response["plan"] = rerun_result

    return response


def get_plan_status(plan_id: str) -> Dict[str, Any]:
    return storage_get_plan_status(plan_id)
async def _run_lodging_stage(
    action_plan: Dict[str, Any],
    correlation_id: str,
    record: Dict[str, Any],
    timeline: StageTimeline,
    *,
    update_current_stage: bool = True,
) -> Tuple[Optional[AirbnbResult], str, Optional[str]]:
    timeline.start("lodging")
    if update_current_stage:
        set_current_stage(record, "lodging")
    update_stage_metrics(record, timeline)

    airbnb_inputs = action_plan.get("inputs", {})
    airbnb_result = await run_in_threadpool(call_airbnb, airbnb_inputs, correlation_id)

    if airbnb_result is None:
        message = "숙소 정보를 불러오지 못했습니다."
        timeline.end("lodging", "error", message)
        update_stage_metrics(record, timeline)
        return None, "error", message

    timeline.end("lodging", "success")
    update_stage_metrics(record, timeline)
    record["airbnb_result"] = airbnb_result.dict()
    return airbnb_result, "success", None
