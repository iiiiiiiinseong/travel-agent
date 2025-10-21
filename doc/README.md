# 개요 
- 작업자 모두에게 공유 될 수 있는 규칙들을 알리기 위한 README.md 파일임.

## Master ↔ 도메인 에이전트 통신 규약

- 모든 HTTP 요청에는 상관관계 ID를 사용한다.
X-Request-ID 헤더로 전달하고, 응답 JSON에도 동일한 값을 correlation_id 필드로 포함한다.
상위 레벨(예: FastAPI 엔드포인트)에서 ID를 생성하며, 미제공 시 각 서비스는 uuid4로 생성한다.

- 응답 JSON 구조는 다음을 기본으로 한다.
```
{
  "status": "success" | "error",
  "code": "network_error" | "invalid_json" | ...,
  "message": "한국어 설명",
  "correlation_id": "UUID 문자열",
  "data": { ... },    // 성공 시 도메인별 결과
  "raw": { ... }      // (옵션) 원본 응답
}
```

- status는 한국어가 아닌 머신 친화 문자열로 고정한다.
- code는 에러 상황일 때만 포함하되 영어로 유지한다.
- 사용자·운영진 메시지는 한국어로 작성한다.
- 로그와 예외 메시지는 한국어로 통일하되, 키 값이나 코드값은 영어를 유지한다.
예시: logger.error("에어비앤비 에이전트 호출 실패 (correlation_id=%s, error=%s)", correlation_id, exc)

- requests 호출 전에는 logger.info로 요청 시작을 알리고, 성공/실패 여부 및 주요 수치를 남긴다.
extra 대신 %s 포맷을 사용해 포맷터 오류를 피한다.

- HTTP 호출 포맷 예시:

```
response = requests.post(
    AIRBNB_AGENT_URL,
    json=payload,
    headers={"X-Request-ID": correlation_id},
    timeout=AIRBNB_AGENT_TIMEOUT,
)
```

에러 분기 기준:
- RequestException → network_error
- response.json() 실패 → invalid_json
- 스키마 검증 실패 → invalid_payload (AirbnbAgentError 등 커스텀 예외 사용)
- 각 도메인 에이전트는 위 규약을 준수하는 JSON을 반환하고, Master는 파싱 후 동일 포맷으로 상위 레이어에 전달한다.
- 향후 다른 에이전트 (Maps, Flights 등)도 이 가이드라인을 그대로 따른다.

추가 권장 사항:
- vFastAPI 라우터에서 X-Request-ID를 추출/생성해 서비스 함수에 인자로 넘긴다.
- 공동 위키나 레포 README에 이 문서를 보관해 신규 팀원이 즉시 참고할 수 있게 한다.
- master-agent /plan 라우터에서 Header로 받은 값을 call_airbnb에 넘기고 있으니, 다른 경로에서도 동일하게 적용. 
- 에이전트에서 새 ID를 만들지 않도록 process_trip_payload 안의 correlation_id = correlation_id or uuid 라인을 제거하거나, 로깅용 보조 ID로 구분해야 혼동이 없음.