# 개요 
- 작업자 모두에게 공유 될 수 있는 규칙들을 알리기 위한 README.md 파일임.

## 통신 규약 (Master ↔ Airbnb Agent)

- 모든 요청은 `X-Request-ID` 헤더를 포함해 추적하며, Master는 전달받은 `plan_id`/`correlation_id`를 자체 저장소에 기록한다.
- Master → Airbnb 요청은 `POST /airbnb_search` JSON 바디로 전송되며, 필드와 타입은 다음과 같다.
  ```json
  {
    "destination": "서울, 대한민국",
    "placeId": null,
    "checkin": "2025-10-28",
    "checkout": "2025-10-31",
    "adults": 2,
    "children": 0,
    "infants": 0,
    "pets": 0,
    "minPrice": 100000,
    "maxPrice": 300000,
    "cursor": null
  }
  ```
  - `destination`은 필수 문자열, 나머지는 선택 입력이며 값이 없으면 `null`로 전달된다.
  - 숫자 필드는 정수형으로 직렬화되어야 한다. (Streamlit UI와 Master Agent가 변환 처리)
- Airbnb → Master 응답은 MCP가 반환한 실데이터를 그대로 정규화한다.
  ```json
  {
    "result": [
      {
        "name": "Modern, super cozy rooftop pool",
        "price": "₩229,938",
        "duration": "4 nights",
        "location": "1 bedroom, 2 beds",
        "url": "https://www.airbnb.com/rooms/..."
      }
    ],
    "note": "Listings fetched via Airbnb MCP integration"
  }
  ```
  - 별도의 `status` 필드는 사용하지 않는다. 실패 시 FastAPI 예외를 통해 오류 응답을 반환하도록 확장 예정.


## Master Orchestrator 아키텍처 (2025-10-21 업데이트)

### 1) 서비스 계층 구조
- `master-agent/fast_api/service/service.py` 핵심 흐름  
  1. agno Agent로 숙박 요청(JSON) 생성 (`generate_action_plan`)  
  2. Airbnb 에이전트 호출 (`call_airbnb`)  
  3. 결과를 보고서 형태로 정리 (`TravelReport`)  
  4. 간단한 검토 결과 반환 (`review_plan`)  
  5. `/plan`에서 JSON 응답으로 패키징
- 눈여겨볼 함수들: `generate_action_plan`, `call_airbnb`, `orchestrate_plan`

### 1-1) 시퀀스 다이어그램 (정상/실패 플로우)
```mermaid
%%{init: {'theme': 'dark'}}%%
sequenceDiagram
    participant User as 사용자
    participant Master as Master Agent (FastAPI)
    participant Airbnb as Airbnb Agent (FastAPI)
    participant MCP as Airbnb MCP (향후)

    User->>Master: POST /plan (여행 요청)
    Master->>Master: generate_action_plan (LLM)
    alt 액션 플랜 LLM 실패
        Master-->>User: {status:"error", warnings:["LLM 액션 플랜 생성 실패"]}
    else 액션 플랜 성공
        Master->>Airbnb: POST /airbnb_search (JSON + X-Request-ID)
        alt Airbnb 응답 성공
            Airbnb-->>Master: listings + note + correlation_id
            Master->>Master: generate_travel_itinerary (LLM)
            alt 일정 패키징 LLM 실패
                Master-->>User: {status:"error", warnings:["여행 일정 작성 오류"]}
            else 일정 패키징 성공
                Master->>Master: review_plan (LLM)
                alt 리뷰 LLM 성공
                    Master-->>User: {status:"success", plan, review}
                else 리뷰 LLM 실패
                    Master-->>User: {status:"needs_revision", plan, warnings}
                end
            end
        else Airbnb 응답 실패/파싱 오류
          Master-->>User: {status:"error", warnings:["숙소 검색 실패"]}
        end
    end

    note over Master,MCP: 향후 Maps/Flights 등 MCP 호출은 Airbnb 단계와 병렬 확장 예정
```

### 2) LLM 설정
- Master는 항상 실제 LLM(OpenAI) 호출을 사용합니다. `.env` 파일에 `OPENAI_API_KEY`가 필수이며 누락 시 애플리케이션이 시작되지 않습니다.

### 3) `/plan` 응답 스키마
```json
{
  "status": "success",
  "message": "서울, 대한민국 숙소 추천 결과입니다.",
  "correlation_id": "...",
  "plan_id": "...",
  "plan": {
    "summary": "서울, 대한민국 숙소 추천 결과입니다.",
    "lodging": {
      "summary": "총 3건",
      "note": "Listings fetched via Airbnb MCP integration",
      "listings": [
        {"name": "...", "price": "...", "duration": "...", "location": "...", "url": "..."}
      ]
    },
    "itinerary_markdown": "# 서울 여행 플래너 ... (Markdown 포맷)"
  },
  "review": {
    "status": "approved",
    "summary": "...",
    "warnings": [],
    "next_actions": []
  },
  "metadata": {
    "generated_at": "...",
    "duration_ms": 123,
    "stage_metrics": [
      {"stage": "action_plan", "label": "여행 플랜 설계", "status": "success", "duration_ms": 4200},
      {"stage": "lodging", "label": "숙소 정보 수집", "status": "success", "duration_ms": 1800},
      {"stage": "itinerary", "label": "맞춤 일정 생성", "status": "success", "duration_ms": 8100},
      {"stage": "review", "label": "플랜 품질 검토", "status": "needs_revision", "duration_ms": 5200,
       "message": "어린이를 위한 활동이 부족합니다."},
      {"stage": "finalize", "label": "최종 패키징", "status": "success", "duration_ms": 600}
    ],
    "available_actions": {
      "regenerate_all": {
        "stage": "full",
        "label": "전체 일정 다시 만들기",
        "description": "입력 내용을 기준으로 전체 프로세스를 처음부터 다시 실행합니다."
      },
      "refresh_lodging": {
        "stage": "lodging",
        "label": "숙소 추천만 새로 받기",
        "description": "기존 플랜을 유지하고 숙소 추천 단계만 다시 실행합니다."
      }
    }
  },
  "action_plan_raw": {
    "inputs": { ... },
    "notes": "..."
  },
  "original_request": { ... }
}
```

### 4) 피드백 & 재실행 API
- `POST /feedback`
  - 입력: `plan_id`, `rating(선택)`, `comment(선택)`, `target_stage`, `user_action` 또는 `retrigger_stage`
  - `user_action`은 `regenerate_all`, `refresh_lodging`, `refresh_itinerary`, `refresh_review` 등 사용자 친화 키를 사용하며, 서버가 내부 단계로 매핑한다.
  - 동작: 피드백을 플랜 히스토리에 기록하고, 액션이 지정되면 해당 단계부터 즉시 재실행하여 갱신된 결과와 새 스테이지 타임라인을 반환
- `POST /plan/{plan_id}/retry`
  - 입력: `stage` (기본값 `full`)
  - 동작: 저장된 요청/액션 플랜/숙소 결과를 활용하여 지정된 단계부터 재실행. 결과는 기존 `plan_id`에 히스토리로 누적됨
- `/plan` 응답에는 항상 `plan_id`가 포함되며, 이를 기반으로 피드백과 재실행을 요청할 수 있음

### 5) 개발/테스트 체크리스트
1. `/plan` 호출 전 `docker-compose up --build` 로 master · airbnb 컨테이너 실행.
2. `.env`에 필요한 환경변수(LLM 키, MCP 설정 등)를 채운 뒤 `docker-compose up --build` 실행하면 세 컨테이너(master/airbnb/streamlit-ui)가 자동으로 해당 변수들을 로드한다.
3. 호스트 → `http://localhost:6001/plan`, 컨테이너 내부 → `http://localhost:6001/plan`. Streamlit UI는 `http://localhost:6002`에서 접근 가능.
4. 실패 응답(`network_error`, `invalid_json`, `agent_not_implemented`) 시 로그의 `correlation_id`를 이용해 master/agent 로그를 동시에 추적.
5. 신규 에이전트 추가 시:
   - 에이전트 컨테이너에서 JSON 스키마 준수
   - master `AGENT_DISPATCHER`에 async 래퍼 연결
   - LLM 액션 플랜에서도 해당 에이전트 태스크 명시

### 6) 환경 변수(.env) 공통 규칙
```
# LLM
LLM_PROVIDER=openai
LLM_MODEL=gpt-4o-mini
LLM_TEMPERATURE=0.2
OPENAI_API_KEY=                     

# TASK / ORCHESTRATION
TASK_MAX_ATTEMPTS=2

# 에이전트 엔드포인트
AIRBNB_AGENT_URL=http://airbnb-agent-is:6000/airbnb_search
AIRBNB_AGENT_TIMEOUT=30
MAPS_AGENT_URL=http://maps-agent:6002/process      # 미구현
FLIGHTS_AGENT_URL=http://flights-agent:6003/process # 미구현
BUDGET_AGENT_URL=http://budget-agent:6004/process   # 미구현

# 로깅
LOG_LEVEL=INFO

# Airbnb MCP / LLM
AIRBNB_MCP_COMMAND="npx -y @openbnb/mcp-server-airbnb --ignore-robots-txt"
AIRBNB_MCP_TIMEOUT=60
AIRBNB_LLM_MODEL=gpt-4o-mini
AIRBNB_LLM_TEMPERATURE=0.2
AIRBNB_LLM_API_KEY=
# (옵션) GOOGLE_MAPS_API_KEY
```
- `.env`는 docker-compose에서 `env_file`로 로드하거나, 각 서비스의 `environment` 섹션에 개별 전달.
- 민감 정보(API Key)는 절대 Git에 커밋하지 말 것.

### 6-1) `/plan` 입력 규격 (Airbnb 연동 중심 PoC)
| 필드 | 타입 | 필수 | 설명 |
|------|------|------|------|
| `location` | string | ✅ | 검색할 위치 (`"서울, 대한민국"`) |
| `place_id` | string | ❌ | Google Place ID (제공 시 location보다 우선) |
| `checkin` / `checkout` | YYYY-MM-DD | ❌ | 체크인 · 체크아웃 날짜 |
| `adults` | int | ✅ | 성인 수 (기본 1) |
| `children` | int | ❌ | 아동 수 (기본 0) |
| `infants` | int | ❌ | 유아 수 (기본 0) |
| `pets` | int | ❌ | 반려동물 수 (기본 0) |
| `min_price` / `max_price` | int | ❌ | 1박당 가격 범위 |
| `cursor` | string | ❌ | MCP 페이징 커서 |
| `notes` | string | ❌ | 추가 선호/요청 사항 |

### 7) 에이전트 응답 예시 및 추가 요청 사항

#### 권장 스키마 (status/data 기반)
```json
{
  "status": "success",
  "correlation_id": "요청과 동일",
  "data": {
    "listings": [
      {
        "id": "listing-001",
        "name": "Vitamin Stay Sinrim Station",
        "price": {
          "amount": 495271,
          "currency": "KRW",
          "display": "₩495,271"
        },
        "duration": {
          "nights": 5,
          "display": "5 nights"
        },
        "url": "https://...",
        "address": "서울 관악구 ...",
        "max_guests": 3,
        "thumbnail": "https://...",
        "notes": "And more. Follow the provided URLs to view the listings."
      }
    ],
    "summary": "서울 숙소 5건을 추천합니다.",
    "currency": "KRW",
    "insights": {
      "note": "더 많은 후보는 URL 참고"
    }
  }
}
```

#### 현재 호환되는 최소 스키마
```json
{
  "destination": "Seoul",
  "result": [
    {"name": "Vitamin Stay Sinrim Station", "price": "₩495,271", "duration": "5 nights"}
  ],
  "note": "And more. Follow the provided URLs to view the listings."
}
```
Master는 위 간소 형식도 처리하지만 다음 항목을 추가로 전달해 주시면 더욱 정교한 플랜 생성이 가능합니다.

- 개별 숙소 고유 ID (`id`, `listing_id` 등)
- 가격의 숫자형 값 (`amount`)과 통화 코드 (`currency`)
- 상세 페이지 URL, 섬네일 이미지, 최대 수용 인원, 침실/욕실 정보
- 체크인/체크아웃 시간, 환불 정책 등 추가 메타데이터

이 정보가 갖춰지면 다른 에이전트(예: 일정/예산)와의 데이터 결합이 훨씬 수월해집니다.
