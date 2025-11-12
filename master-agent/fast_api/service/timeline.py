"""오케스트레이션 단계별 실행 타임라인을 기록하는 모듈."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List

from .models import STAGE_LABELS
from .utils import current_timestamp


logger = logging.getLogger("master_agent.timeline")


class StageTimeline:
    """파이프라인 각 단계를 시작·종료 시각과 함께 기록한다."""

    def __init__(self) -> None:
        self._start_times: Dict[str, float] = {}
        self.stage_metrics: List[Dict[str, Any]] = []

    def start(self, stage: str) -> None:
        self._start_times[stage] = time.time()
        metric = {
            "stage": stage,
            "label": STAGE_LABELS.get(stage, stage),
            "status": "in_progress",
            "started_at": current_timestamp(),
        }
        self.stage_metrics.append(metric)
        logger.info("단계 시작 stage=%s", stage)

    def end(self, stage: str, status: str, message: str | None = None) -> None:
        started = self._start_times.get(stage)
        duration_ms = int((time.time() - started) * 1000) if started else 0

        for metric in reversed(self.stage_metrics):
            if metric.get("stage") == stage:
                metric.update(
                    {
                        "status": status,
                        "duration_ms": duration_ms,
                        "completed_at": current_timestamp(),
                    }
                )
                if message:
                    metric["message"] = message
                break

        logger.info(
            "단계 종료 stage=%s status=%s duration_ms=%s message=%s",
            stage,
            status,
            duration_ms,
            message,
        )

    def to_response(self) -> List[Dict[str, Any]]:
        return [metric.copy() for metric in self.stage_metrics]
