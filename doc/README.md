# 개요 
- 작업자 모두에게 공유 될 수 있는 규칙들을 알리기 위한 README.md 파일임.

## 통신 규약 (Master ↔ Airbnb Agent)

- 모든 요청은 `X-Request-ID` 헤더를 사용하고 응답에는 동일한 `correlation_id`를 포함한다.
- Master → Airbnb 요청 페이로드:
  ```json
  {
    "inputs": {
      "location": "...",
      "placeId": "... or null",
      "checkin": "...",
      "checkout": "...",
      "adults": 2,
      "children": 1,
      "infants": 0,
      "pets": 0,
      "minPrice": 100000,
      "maxPrice": 400000,
      "cursor": null
    },
    "notes": "숙소 검색 시 참고할 요약"
  }
  ```
- Airbnb → Master 응답 (목업 기준):
  ```json
  {
    "status": "success",
    "correlation_id": "...",
    "result": [
      {
        "name": "Hanok Stay Bukchon",
        "price": "₩320,000",
        "duration": "4 nights",
        "location": "종로구, 서울",
        "url": "https://example.com/..."
      }
    ],
    "note": "추가 안내"
  }
  ```
- 오류 케이스는 현재 단순 목업 단계이므로 `status: "success"`만 사용한다. 향후 실데이터 연동 시 에러 스키마를 추가로 정의할 예정.

## Master Orchestrator 아키텍처 (2025-10-21 업데이트)

### 1) 서비스 계층 구조
- `master-agent/fast_api/service/service.py` 핵심 흐름  
  1. agno Agent로 숙박 요청(JSON) 생성 (`generate_action_plan`)  
  2. Airbnb 에이전트 호출 (`call_airbnb`)  
  3. 결과를 보고서 형태로 정리 (`TravelReport`)  
  4. 간단한 검토 결과 반환 (`review_plan`)  
  5. `/plan`에서 JSON 응답으로 패키징
- 눈여겨볼 함수들: `generate_action_plan`, `call_airbnb`, `orchestrate_plan`

### 2) LLM 설정
- 기본값은 `LLM_MOCK_MODE=true`라 agno 호출은 건너뛰고 목업 JSON을 사용합니다.  
- 실 테스트 시 `.env`에 `OPENAI_API_KEY`를 넣고 `LLM_MOCK_MODE=false`로 전환하면 agno Agent가 실제 프롬프트를 사용합니다.

### 3) `/plan` 응답 스키마
```json
{
  "status": "success",
  "message": "서울, 대한민국 숙소 추천 결과입니다.",
  "correlation_id": "...",
  "plan": {
    "summary": "서울, 대한민국 숙소 추천 결과입니다.",
    "lodging": {
      "summary": "총 3건",
      "note": "실제 Airbnb 데이터 연동은 추후 MCP 서버 완성 후 연결됩니다.",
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
    "duration_ms": 123
  },
  "action_plan_raw": {
    "inputs": { ... },
    "notes": "..."
  },
  "original_request": { ... }
}
```

### 5) 개발/테스트 체크리스트
1. `/plan` 호출 전 `docker-compose up --build` 로 master · airbnb 컨테이너 실행.
2. `.env`에 필요한 환경변수(LLM 키, MCP 설정 등)를 채운 뒤 `docker-compose up --build` 실행하면 두 컨테이너가 자동으로 해당 변수들을 로드한다.
3. 호스트 → `http://localhost:6001/plan`, 컨테이너 내부 → `http://localhost:6001/plan`.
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
LLM_MOCK_MODE=true                  # 실 서비스시 false

# TASK / ORCHESTRATION
TASK_MAX_ATTEMPTS=2

# 에이전트 엔드포인트
AIRBNB_AGENT_URL=http://airbnb-agent:6000/process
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
