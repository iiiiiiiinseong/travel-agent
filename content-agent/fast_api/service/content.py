"""콘텐츠 수집 및 추천 서비스 로직."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from textwrap import dedent
from typing import Any, Dict, List, Sequence

from agno.agent import Agent
from agno.models.openai import OpenAIChat
from agno.tools.mcp import MultiMCPTools

from .schemas import (
    ContentAgentPayload,
    ContentFeedback,
    ContentMetadata,
    ContentRefineRequest,
    ContentSearchRequest,
    ContentSearchResponse,
    ResearchNote,
    ToolUsage,
)


logger = logging.getLogger("content_agent")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s", datefmt="%Y-%m-%dT%H:%M:%S")
    )
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False


def _parse_retry_delays(raw_value: str | None) -> Sequence[float]:
    if not raw_value:
        return (1.0, 3.0)
    delays: List[float] = []
    for part in raw_value.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            delay = float(part)
        except ValueError:
            continue
        if delay >= 0:
            delays.append(delay)
    return tuple(delays) or (1.0, 3.0)

_DEFAULT_GOOGLE_CMD = (
    "npx -y @smithery/cli@latest run @smithery-ai/google-maps --profile grubby-reptile-"
    "vshQfV --key 08bc9ee7-fa50-4835-b4ce-5aa628a519a7"
)
_DEFAULT_NAVER_CMD = (
    "npx -y @smithery/cli@latest run @isnow890/naver-search-mcp --profile grubby-reptile-"
    "vshQfV --key 08bc9ee7-fa50-4835-b4ce-5aa628a519a7"
)


@dataclass(frozen=True)
class AgentSettings:
    """LLM 및 MCP 실행 환경에 대한 설정"""

    model: str
    temperature: float
    api_key: str | None
    commands: Sequence[str]
    connect_timeout: float
    retry_delays: Sequence[float]
    log_raw_payload: bool
    log_prompt: bool

    @classmethod
    def from_env(cls) -> "AgentSettings":
        """환경 변수에서 설정값 로드"""

        model = os.getenv("CONTENT_AGENT_MODEL") or os.getenv("LLM_MODEL") or "gpt-4o-mini"
        temperature_raw = os.getenv("CONTENT_AGENT_TEMPERATURE") or os.getenv("LLM_TEMPERATURE") or "0.2"
        temperature = float(temperature_raw)
        api_key = (
            os.getenv("CONTENT_AGENT_API_KEY")
            or os.getenv("LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
        )
        connect_timeout_raw = (
            os.getenv("CONTENT_AGENT_MCP_TIMEOUT")
            or os.getenv("CONTENT_AGENT_CONNECT_TIMEOUT")
            or "30"
        )
        try:
            connect_timeout = float(connect_timeout_raw)
        except ValueError:
            connect_timeout = 30.0
        retry_delays = _parse_retry_delays(os.getenv("CONTENT_AGENT_MCP_RETRIES"))
        log_raw_payload = os.getenv("CONTENT_AGENT_LOG_RAW", "").lower() in {"1", "true", "yes", "on"}
        log_prompt = os.getenv("CONTENT_AGENT_LOG_PROMPT", "").lower() in {"1", "true", "yes", "on"}

        google_cmd = os.getenv("GOOGLE_MAPS_MCP_COMMAND", _DEFAULT_GOOGLE_CMD)
        naver_cmd = os.getenv("NAVER_SEARCH_MCP_COMMAND", _DEFAULT_NAVER_CMD)
        commands = tuple(cmd for cmd in (google_cmd, naver_cmd) if cmd)

        if not commands:
            raise RuntimeError(
                "MCP 명령이 정의되지 않았습니다. GOOGLE_MAPS_MCP_COMMAND / NAVER_SEARCH_MCP_COMMAND를 확인하세요."
            )

        return cls(
            model=model,
            temperature=temperature,
            api_key=api_key,
            commands=commands,
            connect_timeout=connect_timeout,
            retry_delays=retry_delays,
            log_raw_payload=log_raw_payload,
            log_prompt=log_prompt,
        )


def build_request_context(request: ContentSearchRequest) -> Dict[str, Any]:
    return {
        "destination": request.destination,
        "schedule": {
            "start": request.start_date.isoformat() if request.start_date else None,
            "end": request.end_date.isoformat() if request.end_date else None,
        },
        "interests": request.interests,
        "notes": request.notes,
        "party": request.party.dict(),
    }


def build_prompt(request: ContentSearchRequest) -> str:
    context_json = json.dumps(build_request_context(request), ensure_ascii=False, indent=2)
    return dedent(
        f"""
        당신은 한국 여행 콘텐츠 큐레이터입니다. 아래 요청 정보를 바탕으로 친구들과 즐길 수 있는 맛집/경험을 추천하세요.

        요청 정보:
        {context_json}

        사용 가능한 MCP 도구:
        - Google Maps (`google-maps`): 장소의 공식 정보, 좌표, 운영 시간, 평점, place_id 등을 확인합니다.
        - Naver Search (`naver-search-mcp`): 한국어 리뷰와 블로그 후기를 조사해 현지 분위기와 인기 메뉴, 방문 팁을 수집합니다.

        작업 지침:
        1. Google Maps를 활용해 방문 가치가 높은 후보 장소를 선별합니다.
        2. 선별한 각 장소에 대해 Naver Search로 한국어 리뷰/블로그 후기를 찾아 현지 인사이트를 정리합니다.
        3. 두 도구에서 확인한 사실을 결합하여 추천 근거를 작성하고, Google Maps place_id를 이용해 전체 URL을 생성합니다.
        4. 최소 6개 이상의 서로 다른 장소를 추천하고, 중복/체인점만으로 채우지 마세요.
        5. JSON 형식만 출력하며 아래 스키마를 정확히 따르세요:
        {{
          "summary": "전체 추천 요약",
          "research": [
            {{"source": "google_maps", "insight": "Google Maps를 통해 확인한 핵심 요약"}},
            {{"source": "naver_search", "insight": "Naver 검색을 통해 확인한 현지 인사이트"}}
          ],
          "recommendations": [
            {{
              "id": "Google Maps place_id 혹은 고유 식별자",
              "name": "장소 이름",
              "category": "restaurant | cafe | bar | experience 등",
              "description": "간단한 소개",
              "address": "주소",
              "highlights": ["대표 메뉴 혹은 특징", "분위기 요약"],
              "tags": ["키워드", "두세 개"],
              "signature_menu": ["대표 메뉴"],
              "price_range": "가격대 또는 객단가",
              "average_spend": "1인 평균 지출",
              "rating": 4.5,
              "review_count": 128,
              "url": "https://공식-사이트-혹은-상세-링크",
              "map_url": "https://www.google.com/maps/search/?api=1&query_place_id=PLACE_ID",
              "tips": "방문 시 참고할 팁",
              "source": "google_maps" 혹은 "combined"
            }}
          ]
        }}

        요구 사항:
        - research 배열에는 Google Maps와 Naver Search 각각에서 얻은 인사이트가 최소 1개 이상 포함되어야 합니다.
        - recommendations 항목의 source는 정보를 주도한 도구를 나타내며, 두 도구의 정보를 결합했을 경우 "combined"로 표시합니다.
        - url에는 공식 사이트 또는 상세 리뷰 페이지를, map_url에는 Google Maps place_id 기반 링크를 제공하세요.
        - 출력은 UTF-8 한국어를 사용하되, URL을 제외한 나머지는 자연스러운 문장으로 작성하세요.
        """
    ).strip()


def create_agent(settings: AgentSettings, tools: MultiMCPTools) -> Agent:
    return Agent(
        name="Travel Content Researcher",
        role="한국 여행 콘텐츠 조사 및 추천",
        description="Google Maps와 Naver Search MCP를 활용해 최적의 여행지, 맛집, 체험을 선정합니다.",
        model=OpenAIChat(
            id=settings.model,
            api_key=settings.api_key,
            temperature=settings.temperature,
        ),
        output_schema=ContentAgentPayload,
        tools=[tools],
        use_json_mode=True,
        markdown=False,
    )


async def _connect_with_retry(tools: MultiMCPTools, retry_delays: Sequence[float]) -> None:
    attempts = len(retry_delays) + 1
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        try:
            await tools.connect()
            return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == attempts:
                break
            delay = retry_delays[attempt - 1] if attempt - 1 < len(retry_delays) else 0.0
            logger.warning(
                "MCP 도구 연결 실패 (attempt %s/%s): %s. %.1fs 뒤 재시도합니다.",
                attempt,
                attempts,
                exc,
                delay,
            )
            if delay > 0:
                await asyncio.sleep(delay)

    assert last_error is not None
    raise last_error


async def _run_agent(request: ContentSearchRequest, settings: AgentSettings) -> ContentAgentPayload:
    env = {k: v for k, v in os.environ.items() if k.endswith("_API_KEY") or k.startswith("SMITHERY_")}
    tools = MultiMCPTools(
        list(settings.commands),
        env=env or None,
        allow_partial_failure=True,
        timeout_seconds=settings.connect_timeout,
    )

    try:
        await _connect_with_retry(tools, settings.retry_delays)

        agent = create_agent(settings, tools)
        prompt = build_prompt(request)
        if settings.log_prompt:
            logger.info("MCP 명령 실행 (commands=%s)", list(settings.commands))
            logger.info("콘텐츠 요청 파라미터: %s", request.model_dump(mode="json"))
            logger.info("LLM 프롬프트:\n%s", prompt)
        logger.info("LLM 호출 준비 (destination=%s)", request.destination)
        response = await agent.arun(prompt, metadata={"destination": request.destination})
        raw_content: Any = getattr(response, "content", None)
        if settings.log_raw_payload:
            logger.info("Raw MCP 응답: %s", raw_content)

        if isinstance(raw_content, dict):
            return ContentAgentPayload.model_validate(raw_content)
        if isinstance(raw_content, str):
            return ContentAgentPayload.model_validate_json(raw_content)
        if hasattr(response, "get_content_as_string"):
            return ContentAgentPayload.model_validate_json(response.get_content_as_string())
        raise ValueError("LLM 응답을 파싱할 수 없습니다.")
    finally:
        await tools.close()


def build_metadata(request: ContentSearchRequest, research: Sequence[ResearchNote]) -> ContentMetadata:
    used_tools = sorted({note.source for note in research})
    tool_usage = [ToolUsage(tool=tool, notes="사용됨") for tool in used_tools]
    filters = {
        "destination": request.destination,
        "start_date": request.start_date.isoformat() if request.start_date else None,
        "end_date": request.end_date.isoformat() if request.end_date else None,
        "interests": request.interests,
        "notes": request.notes,
        "party": request.party.dict(),
    }
    return ContentMetadata(
        generated_at=datetime.utcnow().isoformat() + "Z",
        filters=filters,
        tool_usage=tool_usage,
    )


def build_response(request: ContentSearchRequest, payload: ContentAgentPayload) -> ContentSearchResponse:
    recommendations = payload.recommendations
    status: str = "success" if recommendations else "partial"
    metadata = build_metadata(request, payload.research)
    return ContentSearchResponse(
        status=status,
        summary=payload.summary,
        research=list(payload.research),
        recommendations=list(recommendations),
        metadata=metadata,
    )


def merge_feedback(filters: ContentSearchRequest, feedback: ContentFeedback) -> ContentSearchRequest:
    notes: List[str] = []
    if filters.notes:
        notes.append(filters.notes.strip())
    if feedback.additional_notes:
        notes.append(feedback.additional_notes.strip())
    if feedback.highlight_ids:
        notes.append(f"특히 추천할 ID: {', '.join(feedback.highlight_ids)}")
    if feedback.disliked_ids:
        notes.append(f"제외할 ID: {', '.join(feedback.disliked_ids)}")

    updated_notes = "\n".join(filter(None, notes)) or None
    return filters.model_copy(update={"notes": updated_notes})


async def search_content(
    request: ContentSearchRequest,
    *,
    settings: AgentSettings | None = None,
) -> ContentSearchResponse:
    """여행 콘텐츠를 검색해 추천 결과를 생성한다."""

    resolved_settings = settings or AgentSettings.from_env()
    payload = await _run_agent(request, resolved_settings)
    response = build_response(request, payload)
    if resolved_settings.log_raw_payload or resolved_settings.log_prompt:
        logger.info("콘텐츠 에이전트 응답: %s", response.model_dump_json(indent=2, ensure_ascii=False))
    return response


async def refine_content(
    request: ContentRefineRequest,
    *,
    settings: AgentSettings | None = None,
) -> ContentSearchResponse:
    """사용자 피드백을 반영하여 검색을 다시 수행한다."""

    resolved_settings = settings or AgentSettings.from_env()
    updated_filters = merge_feedback(request.filters, request.feedback)
    payload = await _run_agent(updated_filters, resolved_settings)
    response = build_response(updated_filters, payload)
    if resolved_settings.log_raw_payload or resolved_settings.log_prompt:
        logger.info(
            "콘텐츠 에이전트 재검색 응답: %s",
            response.model_dump_json(indent=2, ensure_ascii=False),
        )
    return response


__all__ = [
    "AgentSettings",
    "search_content",
    "refine_content",
    "build_metadata",
    "build_request_context",
    "build_prompt",
    "build_response",
    "merge_feedback",
]
