"""LLM 기반 에이전트 정의와 호출 도우미 모음."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

from agno.agent import Agent
from agno.models.openai import OpenAIChat

from .models import AirbnbResult, TravelReport


logger = logging.getLogger("master_agent.llm")


LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")

if not LLM_API_KEY:
    raise RuntimeError("OPENAI_API_KEY (또는 LLM_API_KEY) 환경변수가 설정되어야 합니다.")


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


class LLMInvocationError(RuntimeError):
    """LLM 호출이 실패하거나 예기치 않은 결과를 반환했을 때 발생하는 예외."""


async def _run_agno_agent(agent: Agent, prompt: str, correlation_id: str) -> str:
    try:
        response = await agent.arun(prompt, metadata={"correlation_id": correlation_id})
    except Exception as exc:  # pragma: no cover - network errors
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
            [part if isinstance(part, str) else getattr(part, "content", "") for part in content]
        )
        return merged

    if not isinstance(content, str):
        raise LLMInvocationError("LLM 응답 형식이 문자열이 아닙니다.")

    return content


def build_action_plan_prompt(trip_request: Dict[str, Any]) -> str:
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


async def generate_action_plan(trip_request: Dict[str, Any], correlation_id: str) -> Dict[str, Any]:
    prompt = build_action_plan_prompt(trip_request)
    llm_response = await _run_agno_agent(ACTION_PLAN_AGENT, prompt, correlation_id)

    try:
        plan_dict = json.loads(llm_response)
        logger.info("Action plan generated: %s", llm_response)
        return plan_dict
    except json.JSONDecodeError as exc:
        logger.error("LLM 액션 플랜 파싱 실패 (correlation_id=%s, error=%s)", correlation_id, exc)
        raise LLMInvocationError("LLM 액션 플랜 파싱에 실패했습니다.") from exc


def build_packaging_prompt(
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
    prompt = build_packaging_prompt(trip_request, airbnb_result, action_plan)
    return await _run_agno_agent(PACKAGING_AGENT, prompt, correlation_id)


async def review_plan(report: TravelReport, correlation_id: str) -> Dict[str, Any]:
    payload = {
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
        json.dumps(payload, ensure_ascii=False, indent=2),
        correlation_id,
    )

    try:
        return json.loads(llm_response)
    except json.JSONDecodeError as exc:
        logger.error("리뷰 LLM 응답 파싱 실패 (correlation_id=%s, error=%s)", correlation_id, exc)
        raise LLMInvocationError("LLM 리뷰 응답 파싱에 실패했습니다.") from exc
