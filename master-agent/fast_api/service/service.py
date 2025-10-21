"""
Master Agent 서비스 계층.

이 파일은 현재 단일 모듈로 구성되어 있지만, 각 섹션별로 명확히 주석을 분리하여
향후 orchestrator/llm/agents/tasks 등의 하위 모듈로 손쉽게 확장할 수 있도록 구성되어 있다.
"""

# ---------------------------------------------------------------------------
# 공통 의존성 & 설정
# ---------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Union

import requests
from pydantic import BaseModel, Field, ValidationError

from agno.agent import Agent
from agno.models.openai import OpenAIChat

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("master_agent.service")

AIRBNB_AGENT_URL = os.getenv(
    "AIRBNB_AGENT_URL", "http://airbnb-agent-is:6000/process"
)
AIRBNB_AGENT_TIMEOUT = float(os.getenv("AIRBNB_AGENT_TIMEOUT", "30.0"))

LLM_MOCK_MODE = os.getenv("LLM_MOCK_MODE", "true").lower() != "false"
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "openai")
LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")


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
   - location (필수)
   - placeId (선택, 없으면 null)
   - checkin, checkout (선택, YYYY-MM-DD)
   - adults, children, infants, pets
   - minPrice, maxPrice, cursor
4. notes에는 숙박 추천 시 참고해야 할 요약 정보를 작성하십시오.
"""


def _build_action_plan_prompt(trip_request: Dict[str, Any]) -> str:
    notes = trip_request.get("notes") or "특이사항 없음"
    location = trip_request.get("location", "미정")
    place_id = trip_request.get("place_id")

    prompt = {
        "user_profile": {
            "location": location,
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


def _mock_action_plan(trip_request: Dict[str, Any]) -> Dict[str, Any]:
    inputs = {
        "location": trip_request.get("location", "미정"),
        "placeId": trip_request.get("place_id"),
        "checkin": trip_request.get("checkin"),
        "checkout": trip_request.get("checkout"),
        "adults": trip_request.get("adults", 1),
        "children": trip_request.get("children", 0),
        "infants": trip_request.get("infants", 0),
        "pets": trip_request.get("pets", 0),
        "minPrice": trip_request.get("min_price"),
        "maxPrice": trip_request.get("max_price"),
        "cursor": trip_request.get("cursor"),
    }
    return {
        "inputs": inputs,
        "notes": f"{inputs['location']} 기본 숙소 검색",
    }


def _mock_review(report: TravelReport) -> Dict[str, Any]:
    return {
        "status": "approved",
        "summary": report.summary,
        "warnings": [],
        "next_actions": [],
    }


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


def _fallback_packaged_plan(
    trip_request: Dict[str, Any], listings: List[AirbnbListing], note: Optional[str]
) -> str:
    lines = [
        f"# {trip_request.get('location', '여행지')} 여행 플래너",
        "",
        "## 여행 개요",
        f"- 일정: {trip_request.get('checkin', '미정')} ~ {trip_request.get('checkout', '미정')}",
        f"- 인원 구성: 성인 {trip_request.get('adults', 1)}명 / 어린이 {trip_request.get('children', 0)}명 / 유아 {trip_request.get('infants', 0)}명 / 반려동물 {trip_request.get('pets', 0)}명",
        f"- 메모: {trip_request.get('notes') or '특이사항 없음'}",
        "",
        "## 추천 숙소",
    ]
    for stay in listings:
        lines.extend(
            [
                f"- **{stay.name}** ({stay.location})",
                f"  - 가격: {stay.price}",
                f"  - 기간: {stay.duration}",
                f"  - 링크: {stay.url}",
            ]
        )
    lines.extend(
        [
            "",
            "## 맞춤 일정 제안",
            "- 1일차: 숙소 체크인 후 주변 산책, 야경 명소 방문, 가족과 함께 연말 감성 사진 촬영",
            "- 2일차: 인기 카페 및 미술 전시 관람, 어린이 체험형 박물관 방문, 저녁에는 전통 시장 먹거리 투어",
            "- 3일차: 한강 라이브러리에서 휴식, 겨울 간식 체험, 귀가 준비",
            "",
            "## 추가 팁",
            "- 연말 성수기이므로 식당과 체험 클래스는 미리 예약하세요.",
            "- 겨울철 기온이 낮으니 방한 용품을 챙기고, 아이 동반 시 실내 활동을 교차 배치하면 좋습니다.",
        ]
    )
    if note:
        lines.append(f"- 참고 메모: {note}")
    return "\n".join(lines)


AGNO_LLM_AVAILABLE = bool(
    not LLM_MOCK_MODE and LLM_API_KEY and Agent is not None and OpenAIChat is not None
)

if AGNO_LLM_AVAILABLE:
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
else:  # pragma: no cover - 목업 모드
    ACTION_PLAN_AGENT = None
    PACKAGING_AGENT = None


async def _run_agno_agent(
    agent: Optional["Agent"], prompt: str, correlation_id: str
) -> Optional[str]:
    if agent is None:
        return None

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
        return None

    content = getattr(response, "content", None)
    if content is None:
        return str(response)

    if isinstance(content, list):
        return "\n".join(
            [
                part if isinstance(part, str) else getattr(part, "content", "")
                for part in content
            ]
        )
    return content


async def generate_action_plan(
    trip_request: Dict[str, Any],
    correlation_id: str,
) -> Dict[str, Any]:
    """사용자 입력을 바탕으로 LLM(또는 목업) 액션 플랜 생성."""
    prompt = _build_action_plan_prompt(trip_request)
    llm_response = await _run_agno_agent(
        ACTION_PLAN_AGENT, prompt, correlation_id
    )

    if llm_response is None:
        logger.info(
            "LLM 없이 목업 액션 플랜을 사용합니다. (correlation_id=%s)",
            correlation_id,
        )
        return _mock_action_plan(trip_request)

    try:
        plan_dict = json.loads(llm_response)
        return plan_dict
    except (json.JSONDecodeError, ValidationError) as exc:
        logger.error(
            "LLM 액션 플랜 파싱 실패, 목업으로 대체합니다. "
            "(correlation_id=%s, error=%s)",
            correlation_id,
            exc,
        )
        return _mock_action_plan(trip_request)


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

    if llm_response is None:
        return _fallback_packaged_plan(
            trip_request, airbnb_result.result, airbnb_result.note
        )

    return llm_response


def review_plan(report: TravelReport) -> Dict[str, Any]:
    """LLM 없이 간단한 리뷰 결과를 반환한다."""
    return _mock_review(report)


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
        response = _perform_airbnb_request(payload, correlation_id)
        response.raise_for_status()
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
) -> Dict[str, Any]:
    """전체 오케스트레이션 파이프라인."""
    correlation_id = correlation_id or str(uuid.uuid4())
    started_at = time.time()

    logger.info(
        "여행 플랜 오케스트레이션 시작 (correlation_id=%s, request=%s)",
        correlation_id,
        trip_request,
    )

    action_plan = await generate_action_plan(trip_request, correlation_id)
    airbnb_inputs = action_plan["inputs"]
    airbnb_result = call_airbnb(airbnb_inputs, correlation_id)

    if airbnb_result is None:
        logger.error("숙소 결과를 가져오지 못했습니다. (cid=%s)", correlation_id)
        return {
            "status": "error",
            "message": "숙소 정보를 불러오지 못했습니다.",
            "correlation_id": correlation_id,
        }

    summary = f"{trip_request.get('location', '여행지')} 숙소 추천 결과입니다."
    lodging_section = TravelPlanSection(
        summary=f"총 {len(airbnb_result.result)}건",
        listings=airbnb_result.result,
        note=airbnb_result.note,
    )

    itinerary_markdown = await generate_travel_itinerary(
        trip_request, airbnb_result, action_plan, correlation_id
    )

    report = TravelReport(summary=summary, lodging=lodging_section)
    review = review_plan(report)

    duration_ms = int((time.time() - started_at) * 1000)

    overall_status = "success" if review.get("status") == "approved" else "needs_revision"

    return {
        "status": overall_status,
        "message": review.get("summary", summary),
        "correlation_id": correlation_id,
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
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_ms": duration_ms,
        },
        "action_plan_raw": action_plan,
        "original_request": trip_request,
    }
