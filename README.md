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

```
User ⇄ (FastAPI) master-agent
├─ Plans: 요구 분석, 작업 분해, 품질 검증/재조정 (최대 2회)
├─ Orchestrates:
│ ├─ airbnb-agent ──▶ Airbnb MCP (숙소 검색/상세)
│ ├─ maps-agent ──▶ Travel Planner MCP (장소/경로/시간/타임존)
│ ├─ flights-agent ──▶ (선택) 항공 MCP
│ ├─ forex-agent ──▶ (선택) 환율 MCP
│ └─ translator ──▶ (선택) 번역 MCP
└─ Assembles: Day-by-Day, Legs(거리/시간), Budget, ICS
```

- **Master Agent**: 입력 정규화 → 병렬 리서치 → 경로 계산 → 예산 검증 (초과 시 자동 대체) → 결과 패키징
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
└── docker-compose.yml
```
