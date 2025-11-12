"""마스터 에이전트 서비스 계층에서 공통으로 사용하는 유틸리티 함수 모음."""

from __future__ import annotations

import time


def current_timestamp() -> str:
    """현재 UTC 시각을 ISO-8601 문자열로 반환한다."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
