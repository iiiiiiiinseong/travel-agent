# trip-a2a-project

**유저의 니즈를 파악하고 책임지는 여행 플래너.**

Master Agent가 요구사항을 분석하고, 분야별 에이전트(Airbnb, Maps 등)가 MCP 서버를 통해 실데이터를 수집·검증·조합하여 실행 가능한 일정을 만들어냅니다.

---

## 목표

- 목적지 / 기간 / 예산 / 취향을 바탕으로:
  - 하루 단위 시간표
  - 이동 동선 (거리·소요시간)
  - 숙소 / 식당 후보
  - 예산 브레이크다운
  - ICS 캘린더 제공
  - 사용자 피드백(채팅 또는 폼)을 반영

---

## 아키텍처

> ⚠️ 현재 Master Agent는 모든 단계에서 실제 LLM(OpenAI Chat Completions)을 호출합니다. `.env`에 `OPENAI_API_KEY`가 없으면 서비스가 시작되지 않습니다.

```
User ⇄ (FastAPI) master-agent
├─ Plans: 요구 분석, 작업 분해, 품질 검증/재조정 (최대 2회)
├─ Orchestrates:
│ ├─ airbnb-agent ──▶ Airbnb MCP (숙소 검색/상세)
│ ├─ content-agent ─▶ Google Maps / Naver Search MCP (관광/맛집/체험)
│ ├─ maps-agent ──▶ Travel Planner MCP (장소/경로/시간/타임존)
│ ├─ flights-agent ──▶ (선택) 항공 MCP
│ ├─ forex-agent ──▶ (선택) 환율 MCP
│ └─ translator ──▶ (선택) 번역 MCP
└─ Assembles: Day-by-Day, Legs(거리/시간), Budget, ICS
```

- **Master Agent**: 입력 정규화 → (콘텐츠/숙소 등 에이전트 병렬 호출) → 맞춤 일정 생성 → 품질 검토 → 결과 패키징
- **에이전트 ⇄ MCP**: 표준 **Model Context Protocol (MCP)** 을 통해 외부 데이터 및 기능에 접근
- **부분 실패 허용**: 일부 MCP 장애 시에도 결과를 끝까지 생성 (가정 및 제한 명시)

---

## 리포지토리 구조
```
trip-a2a-project/
├── master-agent/
│ ├── fastapi/
│ │ ├── main.py # /plan 엔드포인트, 오케스트레이션
│ │ ├── router/ # API 라우팅
│ │ └── service/ # Team / Workflow / Validators / ICS
│ └── Dockerfile
│
├── airbnb-agent/
│ ├── fastapi/
│ │ ├── main.py # 숙소 전용 로직 (옵션: 독립 서비스)
│ │ ├── router/
│ │ └── service/
│ └── Dockerfile
│
├── content-agent/
│ ├── fast_api/
│ │ ├── main.py # 콘텐츠 수집 API 진입점
│ │ ├── router/
│ │ └── service/ # collector / normalizer / schemas
│ └── dockerfile
│
└── docker-compose.yml
```

---

## 운영 UI & 피드백 루프

- **Streamlit UI**: `streamlit run streamlit_app.py` (기본 API 주소 `http://localhost:6001`)로 실행하면 비개발자도 여행 요청 입력 → 결과 확인 → 피드백/재실행까지 한 화면에서 테스트 가능
- **피드백 수집**: `POST /feedback` 엔드포인트에 `plan_id`, 평점/코멘트를 전달하면 플랜 히스토리에 기록되고, `retrigger_stage`를 지정하면 해당 단계부터 즉시 재실행됨
- **부분 재실행**: `POST /plan/{plan_id}/retry` 로 `stage`(full/action_plan/content/lodging/itinerary/review)를 지정하여 특정 단계만 재실행해 결과를 업데이트
- Streamlit UI는 단계별 진행 타임라인과 실측 소요 시간을 시각화하며, "숙소만 다시 추천" 같은 사용자 친화 액션으로 즉시 재실행할 수 있습니다.
- 콘텐츠/숙소 수집 단계는 병렬로 실행되며, Streamlit UI에서 에이전트별 진행 상황과 실패 알림을 함께 확인할 수 있습니다.
- 모든 `/plan` 응답에는 `plan_id`와 `metadata.available_actions`가 포함되며, Streamlit UI와 위 API들이 이를 활용해 히스토리를 추적합니다.

---

## 환경 변수 (.env)

| 변수 | 설명 |
| --- | --- |
| `CONTENT_AGENT_URL` | Master Agent가 Content Agent를 호출할 기본 URL |
| `CONTENT_AGENT_MODEL` / `CONTENT_AGENT_TEMPERATURE` | 콘텐츠용 LLM 모델/온도 설정 |
| `GOOGLE_MAPS_MCP_COMMAND`, `NAVER_SEARCH_MCP_COMMAND`,
| `GOOGLE_MAPS_API_KEY`, `NAVER_CLIENT_ID`, `NAVER_CLIENT_SECRET`, `SMITHERY_PROFILE_KEY` | MCP가 외부 API를 호출할 때 필요한 인증 정보 |
