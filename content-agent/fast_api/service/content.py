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
_DEFAULT_GOOGLE_HTTP_URL = "https://server.smithery.ai/@smithery-ai/google-maps/mcp"
_DEFAULT_NAVER_HTTP_URL = "https://server.smithery.ai/@isnow890/naver-search-mcp/mcp"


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

        google_http = (os.getenv("GOOGLE_MAPS_MCP_HTTP_URL", _DEFAULT_GOOGLE_HTTP_URL) or "").strip()
        naver_http = (os.getenv("NAVER_SEARCH_MCP_HTTP_URL", _DEFAULT_NAVER_HTTP_URL) or "").strip()
        google_cmd = os.getenv("GOOGLE_MAPS_MCP_COMMAND", _DEFAULT_GOOGLE_CMD)
        naver_cmd = os.getenv("NAVER_SEARCH_MCP_COMMAND", _DEFAULT_NAVER_CMD)

        commands: List[str] = []
        if google_http:
            commands.append(google_http)
        elif google_cmd:
            commands.append(google_cmd)

        if naver_http:
            commands.append(naver_http)
        elif naver_cmd:
            commands.append(naver_cmd)

        if not commands:
            raise RuntimeError(
                "MCP 접속 정보가 정의되지 않았습니다. GOOGLE_MAPS_MCP_HTTP_URL"
                " / NAVER_SEARCH_MCP_HTTP_URL 또는 해당 COMMAND 값을 확인하세요."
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
        당신은 한국 여행 콘텐츠 큐레이터이자 MCP 도구 오퍼레이터입니다. 아래 요청 정보를 바탕으로 친구들과 즐길 수 있는 맛집/경험을 추천하되, 반드시 아래 절차를 따라 도구를 호출하세요.

        요청 정보:
        {context_json}

        사용 가능한 MCP 도구:
        - Google Maps (`google-maps`): maps_search_places, maps_place_details 등을 활용해 장소 후보와 상세 정보를 수집합니다.
        - Naver Search (`naver-search-mcp`): search_local과 search_blog 등으로 한국어 리뷰·영업 정보·지도 URL을 확보합니다.

        작업 지침:
        1. Google Maps MCP 사용
           - 항상 `maps_search_places`부터 호출합니다. query는 `여행지 + 핵심 카테고리` 조합(예: “이태원 햄버거”, “이태원 루프탑 바”, “이태원 클럽”)으로 최소 3개 이상 구성하고, categories는 요청의 interests/notes에서 우선 추출하세요.
           - 각 query는 최대 2회까지만 radius/location을 변경해 재시도하고, 전체 재시도 횟수는 3회를 넘기지 마세요.
           - 유효한 place_id를 얻었으면 `maps_place_details`를 호출해 rating, price_level, formatted_address, formatted_phone_number, website, opening_hours 등을 확보합니다.
           - place_id나 상세 정보가 없는 후보는 결과에서 제외하세요.
        2. Naver Search MCP 사용
           - Google Maps에서 확정된 후보마다 `search_local`을 호출해 네이버 지도 URL, 전화번호, 리뷰 요약을 확보합니다. 필요하면 `search_blog`로 사용자 후기 1~2건을 보강하고, 최신성 판단이 필요하면 `get_current_korean_time`으로 날짜를 확인하세요.
           - 네이버에서 지도 링크를 얻지 못한 경우에만 Google Maps place_id 기반 URL(`https://www.google.com/maps/place/?q=place_id:<PLACE_ID>`)을 fallback으로 사용합니다.
        3. 데이터 결합
           - 각 장소는 반드시 Google Maps place_id와 둘 이상의 출처 정보(google_maps / naver_search)를 포함해야 합니다.
           - rating/price_range/average_spend 등은 도구 응답에서 직접 가져오고, 추정이 필요한 경우에는 naver/blog 리뷰에 근거한 설명을 `tips` 또는 `highlights`에 명시하세요.
           - 허구의 장소나 임의 생성 데이터는 절대 포함하지 않고, 도구 응답에 근거해 서술합니다.
        4. 결과 제한
           - 최대 6~8개의 고유 장소만 최종 추천합니다. 중복 체인점으로 채우지 말고, 요청 테마(햄버거·루프탑 바·클럽 등)를 골고루 다루세요.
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
              "map_url": "https://map.naver.com/p/search/장소명",
              "tips": "방문 시 참고할 팁",
              "source": "google_maps" 혹은 "combined"
            }}
          ]
        }}

        요구 사항:
        - research 배열에는 Google Maps와 Naver Search 각각에서 얻은 인사이트가 최소 1개 이상 포함되어야 합니다.
        - recommendations 항목의 source는 정보를 주도한 도구를 나타내며, 두 도구의 데이터를 합쳤다면 "combined"로 표기하세요.
        - url에는 공식 사이트 또는 상세 리뷰 페이지를, map_url에는 반드시 `https://map.naver.com/p/search/장소명` 패턴을 사용하세요. 네이버 지도를 찾지 못한 경우에만 Google Maps place_id URL을 사용하십시오.
        - 전체 도구 호출은 총 10회 내외로 제한하되, 최소 6개의 신뢰할 수 있는 추천을 만드는 데 필요한 호출은 반드시 수행하세요.
        - 출력은 UTF-8 한국어를 사용하되, URL을 제외한 나머지는 자연스러운 문장으로 작성하세요.
        - 어떤 단계에서도 허구의 데이터를 만들어내지 말고, 도구 응답이 부족하면 해당 필드를 생략하거나 "정보 부족"으로 표시하세요.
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
