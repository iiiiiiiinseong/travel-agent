"""
Master Agent 서비스 계층.

이 파일은 현재 단일 모듈로 구성되어 있지만, 각 섹션별로 명확히 주석을 분리하여
향후 orchestrator/llm/agents/tasks 등의 하위 모듈로 손쉽게 확장할 수 있도록 구성되어 있다.
"""

# ---------------------------------------------------------------------------
# 공통 의존성 & 설정
# ---------------------------------------------------------------------------
from __future__ import annotations

import copy
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Union, Literal

import requests
from pydantic import BaseModel, Field, ValidationError

from agno.agent import Agent
from agno.models.openai import OpenAIChat

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("master_agent.service")

AIRBNB_AGENT_URL = os.getenv(
    "AIRBNB_AGENT_URL", "http://airbnb-agent-ys:6005/airbnb_search"
)
AIRBNB_AGENT_TIMEOUT = float(os.getenv("AIRBNB_AGENT_TIMEOUT", "30.0"))

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")

if not LLM_API_KEY:
    raise RuntimeError("OPENAI_API_KEY (또는 LLM_API_KEY) 환경변수가 설정되어야 합니다.")


# ---------------------------------------------------------------------------
# 데이터 모델 (향후 schemas.py로 이동 예정)
# ---------------------------------------------------------------------------


class AirbnbListing(BaseModel):
    name: str
    price: str
    duration: str
    location: str
    url: str


class AirbnbResult(BaseModel):
    result: List[AirbnbListing]
    note: Optional[str] = None


class TravelPlanSection(BaseModel):
    summary: str
    listings: List[AirbnbListing]
    note: Optional[str] = None


class TravelReport(BaseModel):
    summary: str
    lodging: TravelPlanSection
    itinerary_markdown: str


class LLMInvocationError(RuntimeError):
    """LLM 호출 실패를 나타내는 사용자 정의 예외."""


# ---------------------------------------------------------------------------
# 타임라인 & 기록 유틸리티
# ---------------------------------------------------------------------------


class StageTimeline:
    """단계별 시작/종료 시각과 결과를 기록한다."""

    def __init__(self) -> None:
        self._start_times: Dict[str, float] = {}
        self.stage_metrics: List[Dict[str, Any]] = []

    def start(self, stage: str) -> None:
        self._start_times[stage] = time.time()

    def end(self, stage: str, status: str, message: Optional[str] = None) -> None:
        started = self._start_times.get(stage)
        duration_ms = int((time.time() - started) * 1000) if started else 0
        metric = {
            "stage": stage,
            "label": STAGE_LABELS.get(stage, stage),
            "status": status,
            "duration_ms": duration_ms,
        }
        if message:
            metric["message"] = message
        self.stage_metrics.append(metric)

    def to_response(self) -> List[Dict[str, Any]]:
        return [metric.copy() for metric in self.stage_metrics]


# ---------------------------------------------------------------------------
# 플랜 저장소 & 헬퍼
# ---------------------------------------------------------------------------


PlanRetryStage = Literal["full", "action_plan", "lodging", "itinerary", "review"]

STAGE_LABELS: Dict[str, str] = {
    "action_plan": "여행 플랜 설계",
    "lodging": "숙소 정보 수집",
    "itinerary": "맞춤 일정 생성",
    "review": "플랜 품질 검토",
    "finalize": "최종 패키징",
}

USER_ACTION_OPTIONS: Dict[str, Dict[str, str]] = {
    "regenerate_all": {
        "stage": "full",
        "label": "전체 일정 다시 만들기",
        "description": "입력 내용을 기준으로 전체 프로세스를 처음부터 다시 실행합니다.",
    },
    "refresh_lodging": {
        "stage": "lodging",
        "label": "숙소 추천만 새로 받기",
        "description": "기존 플랜을 유지하고 숙소 추천 단계만 다시 실행합니다.",
    },
    "refresh_itinerary": {
        "stage": "itinerary",
        "label": "맞춤 일정만 다시 만들기",
        "description": "숙소 정보를 유지하고 일정 작성 단계만 다시 실행합니다.",
    },
    "refresh_review": {
        "stage": "review",
        "label": "리뷰만 다시 확인",
        "description": "생성된 일정은 유지하고 품질 검토 단계만 다시 실행합니다.",
    },
}

_PLAN_STORE: Dict[str, Dict[str, Any]] = {}
_FEEDBACK_LOG: List[Dict[str, Any]] = []


def _current_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _create_plan_record(
    plan_id: str,
    correlation_id: str,
    trip_request: Dict[str, Any],
) -> Dict[str, Any]:
    record = {
        "plan_id": plan_id,
        "correlation_id": correlation_id,
        "request": copy.deepcopy(trip_request),
        "action_plan": None,
        "airbnb_result": None,
        "history": [],
        "feedback": [],
        "created_at": _current_timestamp(),
        "updated_at": _current_timestamp(),
        "stage_metrics": [],
        "current_stage": None,
    }
    _PLAN_STORE[plan_id] = record
    return record


def _get_plan_record(plan_id: str) -> Optional[Dict[str, Any]]:
    return _PLAN_STORE.get(plan_id)


def _require_plan_record(plan_id: str) -> Dict[str, Any]:
    record = _get_plan_record(plan_id)
    if record is None:
        raise KeyError(f"plan_id={plan_id} 를 찾을 수 없습니다.")
    return record


def _snapshot_response(response: Dict[str, Any]) -> Dict[str, Any]:
    # JSON round-trip으로 깊은 복사 (응답 내 변경이 히스토리에 영향을 주지 않도록)
    return json.loads(json.dumps(response, ensure_ascii=False))


def _record_plan_history(record: Dict[str, Any], response: Dict[str, Any]) -> None:
    snapshot = _snapshot_response(response)
    entry = {"timestamp": _current_timestamp(), "response": snapshot}
    record.setdefault("history", []).append(entry)
    record["last_response"] = snapshot
    record["updated_at"] = entry["timestamp"]
    _PLAN_STORE[record["plan_id"]] = record


def _append_feedback(record: Dict[str, Any], feedback: Dict[str, Any]) -> None:
    record.setdefault("feedback", []).append(feedback)
    record["updated_at"] = _current_timestamp()
    _PLAN_STORE[record["plan_id"]] = record
    _FEEDBACK_LOG.append({**feedback, "plan_id": record["plan_id"]})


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
    valid_stages: Dict[str, PlanRetryStage] = {
        "full": "full",
        "action_plan": "action_plan",
        "lodging": "lodging",
        "itinerary": "itinerary",
        "review": "review",
    }
    if normalized not in valid_stages:
        raise ValueError(
            f"지원하지 않는 단계입니다: {stage}. "
            "사용 가능 단계: full, action_plan, lodging, itinerary, review"
        )
    return valid_stages[normalized]


def _attach_available_actions(payload: Dict[str, Any]) -> Dict[str, Any]:
    metadata = payload.setdefault("metadata", {})
    metadata["available_actions"] = USER_ACTION_OPTIONS
    return payload


def _attach_user_note(payload: Dict[str, Any], note_text: Optional[str]) -> Dict[str, Any]:
    if note_text:
        metadata = payload.setdefault("metadata", {})
        metadata["user_note"] = note_text
    return payload


def _set_current_stage(record: Dict[str, Any], stage: Optional[str]) -> None:
    record["current_stage"] = stage
    record["updated_at"] = _current_timestamp()
    _PLAN_STORE[record["plan_id"]] = record


def _update_stage_metrics(record: Dict[str, Any], timeline: StageTimeline) -> None:
    record["stage_metrics"] = timeline.to_response()
    record["updated_at"] = _current_timestamp()
    _PLAN_STORE[record["plan_id"]] = record


# ---------------------------------------------------------------------------
# LLM 인터랙션 (향후 llm.py로 이동 예정)
# ---------------------------------------------------------------------------


ACTION_PLAN_SYSTEM_PROMPT = """
당신은 전문 여행 설계 오케스트레이터입니다. 사용자의 입력을 바탕으로
숙박 에이전트에게 전달할 **단일** 요청 JSON을 만들어 주십시오.

필수 규칙:
1. 반드시 JSON만 출력하십시오.
2. 구조는 {"inputs": {...}, "notes": "..."} 입니다.
3. inputs에는 다음 키를 포함하십시오:
   - destination (필수)
   - placeId (선택, 없으면 null)
   - checkin, checkout (선택, YYYY-MM-DD)
   - adults, children, infants, pets
   - minPrice, maxPrice, cursor
4. notes에는 숙박 추천 시 참고해야 할 요약 정보를 작성하십시오.
"""


def _build_action_plan_prompt(trip_request: Dict[str, Any]) -> str:
    notes = trip_request.get("notes") or "특이사항 없음"
    destination = trip_request.get("destination", "미정")
    place_id = trip_request.get("place_id")

    prompt = {
        "user_profile": {
            "destination": destination,
            "place_id": place_id,
            "checkin": trip_request.get("checkin"),
            "checkout": trip_request.get("checkout"),
            "adults": trip_request.get("adults", 1),
            "children": trip_request.get("children", 0),
            "infants": trip_request.get("infants", 0),
            "pets": trip_request.get("pets", 0),
            "price_range": {
                "min": trip_request.get("min_price"),
                "max": trip_request.get("max_price"),
            },
            "notes": notes,
        },
        "instructions": [
            "아래 사용자 정보를 바탕으로 숙박 추천 요청 JSON을 만들어 주세요.",
            "JSON만 출력하고 마크다운이나 설명은 추가하지 마세요.",
            "모든 통화는 사용자가 제공한 값 그대로 유지하십시오.",
        ],
    }
    return json.dumps(prompt, ensure_ascii=False, indent=2)


PACKAGING_SYSTEM_PROMPT = """
당신은 세계 최고 수준의 여행 플래너입니다. 사용자 요청과 확보된 숙소 목록을 기반으로
한국어 Markdown 형식의 여행 플랜을 작성하십시오.

필수 구조:
1. **여행 개요**: 여행 목적지, 기간, 예상 인원/구성, 사용자가 남긴 메모 요약
2. **추천 숙소 하이라이트**: 각 숙소에 대해 이름, 가격, 위치, 추천 포인트, 링크
3. **맞춤 일정 제안**: 날짜/시간대별 활동(아침/점심/저녁), 이동 방법, 가족/연말 여행 분위기에 맞춘 제안
4. **추가 팁 & 준비물**: 계절별 유의사항, 예산/예약 조언, 아이 동반·반려동물 동반 시 주의점 등

규칙:
- Markdown 헤더(`#`, `##`)와 리스트를 적절히 사용해 가독성을 높이십시오.
- 제공된 숙소 목록 외의 숙소를 새로 만들지 마십시오.
- 숙소 정보가 충분하지 않다면 가장 적합한 3개 이내를 하이라이트하고 나머지는 제안형으로 작성하십시오.
- 일정 제안은 최소 2일 이상으로 구성하고, 날씨/연말 분위기를 반영한 활동을 포함하십시오.
- 결과물 외에 JSON, 주석, 설명 텍스트를 추가하지 마십시오.
"""


ACTION_PLAN_AGENT = Agent(
    name="Master Planner",
    description="사용자 여행 정보를 바탕으로 숙박 에이전트에게 전달할 JSON 요청을 생성합니다.",
    model=OpenAIChat(
        id=LLM_MODEL,
        api_key=LLM_API_KEY,
        temperature=LLM_TEMPERATURE,
    ),
    instructions=[
        ACTION_PLAN_SYSTEM_PROMPT.strip(),
        "JSON 이외의 문자는 절대 출력하지 마십시오.",
    ],
)

PACKAGING_AGENT = Agent(
    name="Travel Plan Composer",
    description="숙소 추천 결과와 사용자 니즈를 종합하여 여행 플래너를 작성합니다.",
    model=OpenAIChat(
        id=LLM_MODEL,
        api_key=LLM_API_KEY,
        temperature=LLM_TEMPERATURE,
    ),
    instructions=[PACKAGING_SYSTEM_PROMPT.strip()],
)


REVIEW_SYSTEM_PROMPT = """
당신은 여행 보고서를 검토하는 품질 관리자입니다.
입력으로 제공되는 JSON(요약, 숙소 정보, 일정 Markdown)을 기반으로 다음 구조의 JSON만 반환하십시오.
{
  "status": "approved" | "needs_revision",
  "summary": "핵심 평가 요약",
  "warnings": ["경고"...],
  "next_actions": ["추가 작업"...]
}
경고가 없으면 빈 배열을 사용하고, 반드시 유효한 JSON 문자열만 출력하십시오.
"""


REVIEW_AGENT = Agent(
    name="Travel Plan Reviewer",
    description="여행 계획 품질을 검토하고 개선 사항을 제안합니다.",
    model=OpenAIChat(
        id=LLM_MODEL,
        api_key=LLM_API_KEY,
        temperature=LLM_TEMPERATURE,
    ),
    instructions=[REVIEW_SYSTEM_PROMPT.strip()],
)


async def _run_agno_agent(
    agent: "Agent", prompt: str, correlation_id: str
) -> str:

    try:
        response = await agent.arun(
            prompt,
            metadata={"correlation_id": correlation_id},
        )
    except Exception as exc:  # pragma: no cover - 네트워크/키 오류 대응
        logger.error(
            "Agno Agent 실행 실패 (agent=%s, correlation_id=%s, error=%s)",
            agent.name,
            correlation_id,
            exc,
        )
        raise LLMInvocationError(str(exc)) from exc

    content = getattr(response, "content", None)
    if content is None:
        raise LLMInvocationError("LLM 응답에 content가 포함되지 않았습니다.")

    if isinstance(content, list):
        merged = "\n".join(
            [
                part if isinstance(part, str) else getattr(part, "content", "")
                for part in content
            ]
        )
        return merged

    if not isinstance(content, str):
        raise LLMInvocationError("LLM 응답 형식이 문자열이 아닙니다.")

    return content


async def generate_action_plan(
    trip_request: Dict[str, Any],
    correlation_id: str,
) -> Dict[str, Any]:
    """사용자 입력을 바탕으로 LLM 액션 플랜 생성."""
    prompt = _build_action_plan_prompt(trip_request)
    llm_response = await _run_agno_agent(
        ACTION_PLAN_AGENT, prompt, correlation_id
    )

    try:
        plan_dict = json.loads(llm_response)
        return plan_dict
    except (json.JSONDecodeError, ValidationError) as exc:
        logger.error(
            "LLM 액션 플랜 파싱 실패 (correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        raise LLMInvocationError("LLM 액션 플랜 파싱에 실패했습니다.") from exc


def _build_packaging_prompt(
    trip_request: Dict[str, Any],
    airbnb_result: AirbnbResult,
    action_plan: Dict[str, Any],
) -> str:
    context = {
        "user_request": trip_request,
        "action_plan_inputs": action_plan,
        "lodging_candidates": [listing.dict() for listing in airbnb_result.result],
        "lodging_note": airbnb_result.note,
    }
    return json.dumps(context, ensure_ascii=False, indent=2)


async def generate_travel_itinerary(
    trip_request: Dict[str, Any],
    airbnb_result: AirbnbResult,
    action_plan: Dict[str, Any],
    correlation_id: str,
) -> str:
    prompt = _build_packaging_prompt(trip_request, airbnb_result, action_plan)
    llm_response = await _run_agno_agent(
        PACKAGING_AGENT, prompt, correlation_id
    )

    return llm_response


async def review_plan(report: TravelReport, correlation_id: str) -> Dict[str, Any]:
    """LLM을 사용하여 최종 플랜을 검토한다."""
    prompt_payload = {
        "summary": report.summary,
        "lodging": {
            "summary": report.lodging.summary,
            "note": report.lodging.note,
            "listings": [listing.dict() for listing in report.lodging.listings],
        },
        "itinerary_markdown": report.itinerary_markdown,
    }

    llm_response = await _run_agno_agent(
        REVIEW_AGENT,
        json.dumps(prompt_payload, ensure_ascii=False, indent=2),
        correlation_id,
    )

    try:
        parsed = json.loads(llm_response)
        return parsed
    except json.JSONDecodeError as exc:
        logger.error(
            "리뷰 LLM 응답 파싱 실패 (correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        raise LLMInvocationError("LLM 리뷰 응답 파싱에 실패했습니다.") from exc


async def _assemble_final_plan(
    trip_request: Dict[str, Any],
    action_plan: Dict[str, Any],
    airbnb_result: AirbnbResult,
    correlation_id: str,
    plan_id: str,
    record: Dict[str, Any],
    started_at: float,
    timeline: StageTimeline,
) -> Dict[str, Any]:
    summary = f"{trip_request.get('destination', '여행지')} 숙소 추천 결과입니다."
    lodging_section = TravelPlanSection(
        summary=f"총 {len(airbnb_result.result)}건",
        listings=airbnb_result.result,
        note=airbnb_result.note,
    )

    timeline.start("itinerary")
    _set_current_stage(record, "itinerary")
    try:
        itinerary_markdown = await generate_travel_itinerary(
            trip_request, airbnb_result, action_plan, correlation_id
        )
    except LLMInvocationError as exc:
        logger.error(
            "여행 일정 패키징 실패 (correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        duration_ms = int((time.time() - started_at) * 1000)
        timeline.end("itinerary", "error", str(exc))
        _update_stage_metrics(record, timeline)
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
                "generated_at": _current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "action_plan_raw": action_plan,
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        _record_plan_history(record, response)
        return response

    timeline.end("itinerary", "success")
    _update_stage_metrics(record, timeline)

    report = TravelReport(
        summary=summary,
        lodging=lodging_section,
        itinerary_markdown=itinerary_markdown,
    )

    timeline.start("review")
    _set_current_stage(record, "review")
    try:
        review = await review_plan(report, correlation_id)
    except LLMInvocationError as exc:
        logger.error(
            "여행 플랜 리뷰 실패 (correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        review = {
            "status": "needs_revision",
            "summary": "리뷰 단계에서 오류가 발생했습니다.",
            "warnings": [str(exc)],
            "next_actions": ["LLM 리뷰 프롬프트를 점검하고 재실행하십시오."],
        }
        timeline.end("review", "error", str(exc))
        _update_stage_metrics(record, timeline)
    else:
        timeline.end("review", "success")
        _update_stage_metrics(record, timeline)

    duration_ms = int((time.time() - started_at) * 1000)
    timeline.start("finalize")
    _set_current_stage(record, "finalize")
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
        },
        "review": review,
        "metadata": {
            "generated_at": _current_timestamp(),
            "duration_ms": duration_ms,
            "stage_metrics": timeline.to_response(),
        },
        "action_plan_raw": action_plan,
        "original_request": copy.deepcopy(trip_request),
    }

    timeline.end("finalize", "success")
    _update_stage_metrics(record, timeline)
    _set_current_stage(record, "complete")
    response["metadata"]["stage_metrics"] = timeline.to_response()
    response = _attach_available_actions(response)
    _record_plan_history(record, response)
    return response


# ---------------------------------------------------------------------------
# 에이전트 어댑터 (향후 agents/ 모듈로 이동 예정)
# ---------------------------------------------------------------------------


def _build_airbnb_payload(
    trip_request: Union[str, Dict[str, Any]]
) -> Dict[str, Any]:
    """에어비앤비 에이전트로 전송할 페이로드를 표준화한다."""
    if isinstance(trip_request, dict):
        return trip_request

    if isinstance(trip_request, str):
        return {"query": trip_request}

    raise TypeError("trip_request는 str 또는 dict 이어야 합니다.")


def _perform_airbnb_request(
    payload: Dict[str, Any], correlation_id: str
) -> requests.Response:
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
        logging.info('1')
        response = _perform_airbnb_request(payload, correlation_id)
        logging.info('2')
        response.raise_for_status()
        logging.info('3')
    except requests.exceptions.RequestException as exc:
        logger.error("에어비앤비 에이전트 네트워크 오류 (cid=%s): %s", correlation_id, exc)
        return None

    try:
        raw = response.json()
        parsed = AirbnbResult(**raw)
        return parsed
    except (ValueError, ValidationError) as exc:
        logger.error("에어비앤비 응답 파싱 실패 (cid=%s): %s", correlation_id, exc)
        return None




# ---------------------------------------------------------------------------
# 오케스트레이션 엔트리 포인트 (향후 orchestrator.py로 이동 예정)
# ---------------------------------------------------------------------------


async def orchestrate_plan(
    trip_request: Dict[str, Any],
    correlation_id: Optional[str] = None,
    plan_id: Optional[str] = None,
) -> Dict[str, Any]:
    """전체 오케스트레이션 파이프라인."""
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

    record = _get_plan_record(plan_id)
    if record is None:
        record = _create_plan_record(plan_id, correlation_id, trip_request)
    else:
        record["request"] = copy.deepcopy(trip_request)
        record["correlation_id"] = correlation_id
        record["updated_at"] = _current_timestamp()
        _PLAN_STORE[plan_id] = record

    timeline.start("action_plan")
    _set_current_stage(record, "action_plan")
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
        _update_stage_metrics(record, timeline)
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
                "generated_at": _current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        _record_plan_history(record, response)
        return response

    timeline.end("action_plan", "success")
    _update_stage_metrics(record, timeline)
    record["action_plan"] = copy.deepcopy(action_plan)
    _PLAN_STORE[plan_id] = record

    timeline.start("lodging")
    _set_current_stage(record, "lodging")
    airbnb_inputs = action_plan.get("inputs", {})
    airbnb_result = call_airbnb(airbnb_inputs, correlation_id)

    if airbnb_result is None:
        logger.error(
            "숙소 결과를 가져오지 못했습니다. (correlation_id=%s, plan_id=%s)",
            correlation_id,
            plan_id,
        )
        duration_ms = int((time.time() - started_at) * 1000)
        timeline.end("lodging", "error", "숙소 정보를 불러오지 못했습니다.")
        _update_stage_metrics(record, timeline)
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
                "generated_at": _current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "action_plan_raw": action_plan,
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        _record_plan_history(record, response)
        return response

    timeline.end("lodging", "success")
    _update_stage_metrics(record, timeline)
    record["airbnb_result"] = airbnb_result.dict()
    _PLAN_STORE[plan_id] = record

    return await _assemble_final_plan(
        trip_request,
        action_plan,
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

    record = _require_plan_record(plan_id)
    correlation_id = correlation_id or str(uuid.uuid4())
    record["correlation_id"] = correlation_id
    record["updated_at"] = _current_timestamp()
    _PLAN_STORE[plan_id] = record

    trip_request = copy.deepcopy(record.get("request", {}))
    if not trip_request:
        raise ValueError(f"plan_id={plan_id} 에 저장된 원본 요청이 없습니다.")

    note_text = (user_note or "").strip()
    if note_text:
        existing_note = trip_request.get("notes") or ""
        separator = "\n\n" if existing_note else ""
        trip_request["notes"] = f"{existing_note}{separator}사용자 재요청: {note_text}"
        record["request"] = copy.deepcopy(trip_request)
        _PLAN_STORE[plan_id] = record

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

    if stage_value == "lodging":
        action_plan = record.get("action_plan")
        regenerate_plan = action_plan is None or bool(note_text)
        if regenerate_plan:
            timeline.start("action_plan")
            _set_current_stage(record, "action_plan")
            action_plan = await generate_action_plan(trip_request, correlation_id)
            timeline.end("action_plan", "success")
            _update_stage_metrics(record, timeline)
            record["action_plan"] = copy.deepcopy(action_plan)
            _PLAN_STORE[plan_id] = record

        timeline.start("lodging")
        _set_current_stage(record, "lodging")
        airbnb_result = call_airbnb(action_plan.get("inputs", {}), correlation_id)
        if airbnb_result is None:
            logger.error(
                "재실행 중 숙소 결과를 가져오지 못했습니다. (plan_id=%s)", plan_id
            )
            duration_ms = int((time.time() - started_at) * 1000)
            timeline.end("lodging", "error", "숙소 정보를 불러오지 못했습니다.")
            _update_stage_metrics(record, timeline)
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
                    "generated_at": _current_timestamp(),
                    "duration_ms": duration_ms,
                    "stage_metrics": timeline.to_response(),
                },
                "action_plan_raw": action_plan,
                "original_request": copy.deepcopy(trip_request),
            }
            response = _attach_available_actions(response)
            response = _attach_user_note(response, note_text)
            _record_plan_history(record, response)
            return response

        timeline.end("lodging", "success")
        _update_stage_metrics(record, timeline)
        record["airbnb_result"] = airbnb_result.dict()
        _PLAN_STORE[plan_id] = record

        response = await _assemble_final_plan(
            trip_request,
            action_plan,
            airbnb_result,
            correlation_id,
            plan_id,
            record,
            started_at,
            timeline,
        )
        response = _attach_user_note(response, note_text)
        return response

    if stage_value == "itinerary":
        action_plan = record.get("action_plan")
        airbnb_snapshot = record.get("airbnb_result")
        if action_plan is None or airbnb_snapshot is None:
            return await rerun_plan(plan_id, "lodging", correlation_id)

        airbnb_result = AirbnbResult(**airbnb_snapshot)
        response = await _assemble_final_plan(
            trip_request,
            action_plan,
            airbnb_result,
            correlation_id,
            plan_id,
            record,
            started_at,
            timeline,
        )
        response = _attach_user_note(response, note_text)
        return response

    # stage_value == "review"
    last_response = record.get("last_response")
    if not last_response or "plan" not in last_response:
        return await rerun_plan(plan_id, "itinerary", correlation_id)

    timeline.start("review")
    _set_current_stage(record, "review")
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
        logger.error(
            "리뷰 재실행 실패 (plan_id=%s, error=%s)",
            plan_id,
            exc,
        )
        duration_ms = int((time.time() - started_at) * 1000)
        timeline.end("review", "error", str(exc))
        _update_stage_metrics(record, timeline)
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
                "generated_at": _current_timestamp(),
                "duration_ms": duration_ms,
                "stage_metrics": timeline.to_response(),
            },
            "plan": plan_section,
            "action_plan_raw": record.get("action_plan"),
            "original_request": copy.deepcopy(trip_request),
        }
        response = _attach_available_actions(response)
        response = _attach_user_note(response, note_text)
        _record_plan_history(record, response)
        return response

    duration_ms = int((time.time() - started_at) * 1000)
    timeline.end("review", "success")
    _update_stage_metrics(record, timeline)
    timeline.start("finalize")
    _set_current_stage(record, "finalize")
    refreshed = _snapshot_response(last_response)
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
            "generated_at": _current_timestamp(),
            "duration_ms": duration_ms,
            "stage_metrics": timeline.to_response(),
        }
    )
    timeline.end("finalize", "success")
    metadata["stage_metrics"] = timeline.to_response()
    _update_stage_metrics(record, timeline)
    _set_current_stage(record, "complete")
    refreshed = _attach_available_actions(refreshed)
    refreshed = _attach_user_note(refreshed, note_text)
    _record_plan_history(record, refreshed)
    return refreshed


async def submit_feedback(
    feedback: Dict[str, Any],
    correlation_id: Optional[str] = None,
) -> Dict[str, Any]:
    plan_id = feedback.get("plan_id")
    if not plan_id:
        raise ValueError("plan_id가 필요합니다.")

    record = _require_plan_record(plan_id)
    user_action_key = feedback.get("user_action")
    action_meta: Optional[Dict[str, str]] = None
    if user_action_key:
        normalized_key = user_action_key.strip().lower()
        _resolve_user_action(normalized_key)  # 검증
        action_meta = USER_ACTION_OPTIONS[normalized_key]
        user_action_key = normalized_key

    entry = {
        "feedback_id": str(uuid.uuid4()),
        "submitted_at": _current_timestamp(),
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

    _append_feedback(record, entry)

    response: Dict[str, Any] = {
        "status": "recorded",
        "plan_id": plan_id,
        "feedback": entry,
        "available_actions": USER_ACTION_OPTIONS,
    }

    if stage_to_run is not None:
        action_payload = {
            "stage": stage_to_run,
        }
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
    record = _PLAN_STORE.get(plan_id)
    if record is None:
        raise KeyError(f"plan_id={plan_id} 를 찾을 수 없습니다.")
    return {
        "plan_id": plan_id,
        "stage_metrics": record.get("stage_metrics", []),
        "current_stage": record.get("current_stage"),
        "updated_at": record.get("updated_at"),
        "original_request": record.get("request"),
        "last_response": record.get("last_response"),
    }
