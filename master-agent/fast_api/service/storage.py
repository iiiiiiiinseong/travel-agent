"""오케스트레이션 상태를 메모리에 보관하기 위한 저장소 유틸리티."""

from __future__ import annotations

import copy
import json
import logging
from typing import Any, Dict, List, Optional

from .utils import current_timestamp


logger = logging.getLogger("master_agent.storage")

_PLAN_STORE: Dict[str, Dict[str, Any]] = {}
_FEEDBACK_LOG: List[Dict[str, Any]] = []


def create_plan_record(plan_id: str, correlation_id: str, trip_request: Dict[str, Any]) -> Dict[str, Any]:
    record = {
        "plan_id": plan_id,
        "correlation_id": correlation_id,
        "request": copy.deepcopy(trip_request),
        "action_plan": None,
        "content_result": None,
        "airbnb_result": None,
        "history": [],
        "feedback": [],
        "created_at": current_timestamp(),
        "updated_at": current_timestamp(),
        "stage_metrics": [],
        "current_stage": None,
    }
    _PLAN_STORE[plan_id] = record
    logger.info("Created plan record plan_id=%s correlation_id=%s", plan_id, correlation_id)
    return record


def get_plan_record(plan_id: str) -> Optional[Dict[str, Any]]:
    return _PLAN_STORE.get(plan_id)


def require_plan_record(plan_id: str) -> Dict[str, Any]:
    record = get_plan_record(plan_id)
    if record is None:
        raise KeyError(f"plan_id={plan_id} 를 찾을 수 없습니다.")
    return record


def snapshot_response(response: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(json.dumps(response, ensure_ascii=False))


def record_plan_history(record: Dict[str, Any], response: Dict[str, Any]) -> None:
    snapshot = snapshot_response(response)
    entry = {"timestamp": current_timestamp(), "response": snapshot}
    record.setdefault("history", []).append(entry)
    record["last_response"] = snapshot
    record["updated_at"] = entry["timestamp"]
    _PLAN_STORE[record["plan_id"]] = record
    logger.info("History appended plan_id=%s", record["plan_id"])


def append_feedback(record: Dict[str, Any], feedback: Dict[str, Any]) -> None:
    record.setdefault("feedback", []).append(feedback)
    record["updated_at"] = current_timestamp()
    _PLAN_STORE[record["plan_id"]] = record
    _FEEDBACK_LOG.append({**feedback, "plan_id": record["plan_id"]})
    logger.info("Feedback appended plan_id=%s", record["plan_id"])


def set_current_stage(record: Dict[str, Any], stage: Optional[str]) -> None:
    record["current_stage"] = stage
    record["updated_at"] = current_timestamp()
    _PLAN_STORE[record["plan_id"]] = record


def update_stage_metrics(record: Dict[str, Any], timeline) -> None:
    record["stage_metrics"] = timeline.to_response()
    record["updated_at"] = current_timestamp()
    _PLAN_STORE[record["plan_id"]] = record


def get_plan_status(plan_id: str) -> Dict[str, Any]:
    record = require_plan_record(plan_id)
    return {
        "plan_id": plan_id,
        "stage_metrics": record.get("stage_metrics", []),
        "current_stage": record.get("current_stage"),
        "updated_at": record.get("updated_at"),
        "original_request": record.get("request"),
        "last_response": record.get("last_response"),
    }
