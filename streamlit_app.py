"""Streamlit 기반 내부 운영/사용자 UI.

Master Agent REST API를 호출해 여행 플랜을 생성하고,
플랜 히스토리/리뷰/피드백을 한 화면에서 관리할 수 있도록 지원한다.
"""

from __future__ import annotations

import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

import requests
import streamlit as st


DEFAULT_API_BASE = os.getenv("MASTER_API_URL") or ""

STAGE_SEQUENCE = [
    ("action_plan", "여행 에이전트가 작업 플랜을 설계 중..."),
    ("agents", "협업 에이전트들이 작업 중..."),
    ("itinerary", "맞춤 일정을 구성하는 중..."),
    ("review", "여행 플랜을 검토하고 있습니다..."),
    ("finalize", "결과를 정리하는 중..."),
]

PARALLEL_STAGE_MAP = {
    "agents": [
        ("content", "콘텐츠 수집"),
        ("lodging", "숙소 수집"),
    ],
}

STAGE_HINTS = [label for _, label in STAGE_SEQUENCE]

DEFAULT_ACTIONS = {
    "regenerate_all": {
        "stage": "full",
        "label": "전체 일정 다시 만들기",
        "description": "입력 정보를 바탕으로 모든 단계를 처음부터 다시 실행합니다.",
    },
    "refresh_lodging": {
        "stage": "lodging",
        "label": "숙소 추천만 새로 받기",
        "description": "숙소 추천부터 이후 단계까지 다시 실행합니다.",
    },
    "refresh_content": {
        "stage": "content",
        "label": "콘텐츠 다시 찾기",
        "description": "여행 콘텐츠 추천만 새로 수집하고 이후 단계를 업데이트합니다.",
    },
    "refresh_itinerary": {
        "stage": "itinerary",
        "label": "일정만 다시 구성하기",
        "description": "현재 숙소 정보를 유지하고 일정 작성부터 다시 실행합니다.",
    },
    "refresh_review": {
        "stage": "review",
        "label": "리뷰만 다시 확인",
        "description": "생성된 일정은 유지하고 품질 검토 단계만 다시 실행합니다.",
    },
}


def _safe_post(url: str, payload: Dict[str, Any], headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    try:
        response = requests.post(url, json=payload, headers=headers or {})
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:  # pragma: no cover - UI 피드백용
        raise RuntimeError(f"API 요청 실패: {exc}") from exc


def _safe_get(url: str) -> Optional[Dict[str, Any]]:
    try:
        response = requests.get(url)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None


def _fetch_stage_state(api_base: str, plan_id: str) -> Dict[str, Any]:
    data = _safe_get(f"{api_base}/plan/{plan_id}/status")
    return data or {}


def _render_stage_progress(
    placeholder: "streamlit.delta_generator.DeltaGenerator",
    progress_bar: "streamlit.delta_generator.DeltaGenerator",
    stage_state: Dict[str, Any],
) -> None:
    stage_metrics = stage_state.get("stage_metrics", [])
    current_stage = stage_state.get("current_stage")
    total = len(STAGE_SEQUENCE)
    metrics_by_stage = {metric.get("stage"): metric for metric in stage_metrics}
    stage_keys = {stage_key for stage_key, _ in STAGE_SEQUENCE}
    lines: List[str] = []

    for idx, (stage_key, hint_text) in enumerate(STAGE_SEQUENCE):
        metric = metrics_by_stage.get(stage_key)
        if metric:
            status = metric.get("status")
            if status == "success":
                icon = "✅"
                duration = _format_duration(metric.get("duration_ms", 0))
                line = f"{idx + 1}. {icon} {hint_text} — {duration}"
            elif status == "in_progress":
                icon = "▶️"
                line = f"{idx + 1}. {icon} {hint_text}"
            else:
                icon = "⚠️"
                duration = _format_duration(metric.get("duration_ms", 0))
                line = f"{idx + 1}. {icon} {hint_text} — {duration}"
            if metric.get("message") and stage_key not in PARALLEL_STAGE_MAP:
                line += f"\n    ↳ {metric['message']}"
            lines.append(line)
            if stage_key in PARALLEL_STAGE_MAP:
                for sub_key, sub_label in PARALLEL_STAGE_MAP[stage_key]:
                    sub_metric = metrics_by_stage.get(sub_key)
                    if not sub_metric:
                        continue
                    sub_status = sub_metric.get("status")
                    sub_icon = "🟢" if sub_status == "success" else "⚠️" if sub_status not in {"in_progress", "success"} else "▶️"
                    sub_duration = _format_duration(sub_metric.get("duration_ms", 0))
                    sub_message = sub_metric.get("message")
                    sub_line = f"    • {sub_icon} {sub_label} — {sub_status}"
                    if sub_status == "success":
                        sub_line = f"    • ✅ {sub_label} — {sub_duration}"
                    elif sub_status == "in_progress":
                        sub_line = f"    • ▶️ {sub_label}"
                    if sub_status not in {"success", "in_progress"}:
                        sub_line = f"    • ⚠️ {sub_label} — {sub_status}"
                    if sub_message:
                        sub_line += f"\n       ↳ {sub_message}"
                    lines.append(sub_line)
        else:
            icon = "🔜" if current_stage == stage_key else "⏳"
            lines.append(f"{idx + 1}. {icon} {hint_text}")

    placeholder.markdown("\n".join(lines))
    num_success = sum(
        1
        for metric in stage_metrics
        if metric.get("status") == "success" and metric.get("stage") in stage_keys
    )
    progress_value = num_success / total if total else 0
    progress_bar.progress(progress_value if progress_value < 1 else 1.0)


def _call_with_stage_progress(
    url: str,
    payload: Dict[str, Any],
    plan_id: str,
    api_base: str,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    placeholder = st.empty()
    progress = st.progress(0)
    last_stage_state: Dict[str, Any] = {}

    def _render(stage_state: Dict[str, Any]) -> None:
        if stage_state:
            _render_stage_progress(placeholder, progress, stage_state)
        else:
            lines = [f"{idx + 1}. ⏳ {hint}" for idx, hint in enumerate(STAGE_HINTS)]
            placeholder.markdown("\n".join(lines))
            progress.progress(0.05)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(_safe_post, url, payload, headers)
        while not future.done():
            stage_state = _fetch_stage_state(api_base, plan_id)
            if stage_state:
                last_stage_state = stage_state
            _render(stage_state)
            time.sleep(1.0)
        try:
            result = future.result()
        except RuntimeError as exc:
            fallback = (last_stage_state or {}).get("last_response")
            if fallback:
                result = fallback
            else:
                placeholder.error(str(exc))
                progress.empty()
                raise

    final_state = {
        "stage_metrics": result.get("metadata", {}).get("stage_metrics", []),
        "current_stage": "complete",
    }
    if not final_state["stage_metrics"]:
        final_state = last_stage_state or _fetch_stage_state(api_base, plan_id)
    _render(final_state)
    progress.progress(1.0)
    return result


def _format_duration(duration_ms: int) -> str:
    seconds = max(duration_ms / 1000.0, 0)
    minutes = int(seconds // 60)
    remain = seconds - minutes * 60
    if minutes:
        return f"{minutes}분 {remain:.1f}초"
    return f"{remain:.1f}초"


def _render_timeline(stage_metrics: List[Dict[str, Any]]) -> None:
    if not stage_metrics:
        st.info("단계별 실행 정보가 제공되지 않았습니다.")
        return

    st.markdown("### 진행 단계")
    for idx, metric in enumerate(stage_metrics, start=1):
        status = metric.get("status")
        icon = "🟢" if status == "success" else "⚠️"
        label = metric.get("label", metric.get("stage", f"단계 {idx}"))
        duration = metric.get("duration_ms", 0)
        message = metric.get("message")
        st.markdown(f"{idx}. {icon} **{label}** — {_format_duration(duration)}")
        if message:
            st.caption(message)


def _render_content_recommendations(content_block: Dict[str, Any]) -> None:
    st.markdown("#### 여행 콘텐츠 추천")
    if not content_block:
        st.info("콘텐츠 추천 데이터가 없습니다.")
        return

    metadata = content_block.get("metadata", {})
    cols = st.columns(2)

    def _render_list(target: List[Dict[str, Any]], title: str, container) -> None:
        with container:
            st.markdown(f"**{title}**")
            if not target:
                st.write("추천 항목이 없습니다.")
                return
            for item in target[:8]:
                name = item.get("name", "이름 미정")
                category = item.get("category", "-")
                rating = item.get("rating")
                review_count = item.get("review_count")
                desc = item.get("description") or item.get("summary") or ""
                detail_url = item.get("url")
                map_url = item.get("map_url") or (detail_url if detail_url and "google" in detail_url.lower() else None)
                chips = ", ".join(item.get("tags") or [])
                price_range = item.get("price_range")
                average_spend = item.get("average_spend")
                signature_menu = item.get("signature_menu") or []
                tips = item.get("tips")
                header = f"- **{name}** ({category})"
                if rating:
                    header += f" ⭐ {rating}"
                if review_count:
                    header += f" ({review_count} reviews)"
                st.markdown(header)
                if desc:
                    truncated = desc if len(desc) <= 160 else desc[:157] + "..."
                    st.caption(truncated)
                if chips:
                    st.caption(f"태그: {chips}")
                info_bits = []
                if price_range:
                    info_bits.append(f"가격대 {price_range}")
                if average_spend:
                    info_bits.append(f"객단가 {average_spend}")
                if info_bits:
                    st.caption(" · ".join(info_bits))
                if signature_menu:
                    st.caption("대표 메뉴: " + ", ".join(signature_menu[:4]))
                if tips:
                    st.caption(f"Tip: {tips}")
                primary_link = detail_url or map_url
                if primary_link:
                    st.caption(f"[자세히 보기]({primary_link})")
                if map_url:
                    label = "지도 보기" if not (map_url == primary_link) else "지도 상세"
                    st.caption(f"[{label}]({map_url})")

    _render_list(content_block.get("primary_items", []), "우선 추천", cols[0])
    _render_list(content_block.get("alternative_items", []), "대안 추천", cols[1])

    meta_line = f"생성 시각: {metadata.get('generated_at', '-')}"
    if metadata.get("fallback_used"):
        meta_line += " · 일부 데이터는 기본값으로 대체되었습니다."
    st.caption(meta_line)


def _render_plan_details(plan_result: Dict[str, Any]) -> None:
    status = plan_result.get("status", "unknown")
    st.subheader("플랜 결과")
    st.write(f"상태: **{status}** / 메시지: {plan_result.get('message', '')}")
    st.write(f"Correlation ID: `{plan_result.get('correlation_id')}`")
    st.write(f"Plan ID: `{plan_result.get('plan_id')}`")

    metadata = plan_result.get("metadata", {})
    total_duration = metadata.get("duration_ms")
    duration_text = _format_duration(total_duration) if total_duration is not None else "-"
    st.write(
        f"생성 시각: {metadata.get('generated_at', '-')} / 처리 시간: {duration_text}"
    )

    stage_metrics = metadata.get("stage_metrics", [])
    _render_timeline(stage_metrics)

    plan = plan_result.get("plan")
    if plan:
        st.markdown("### 플랜 요약")
        st.write(plan.get("summary", ""))
        cols = st.columns(2)
        with cols[0]:
            st.markdown("#### 숙소 정보")
            st.json(plan.get("lodging", {}))
        with cols[1]:
            st.markdown("#### 여행 일정")
            st.markdown(plan.get("itinerary_markdown", "_생성된 일정이 없습니다._"))
        content_block = plan.get("content") or plan_result.get("content")
        if content_block:
            _render_content_recommendations(content_block)
        else:
            st.info("콘텐츠 추천 정보가 아직 포함되지 않았습니다.")

    review = plan_result.get("review")
    if review:
        st.markdown("### 리뷰")
        st.json(review)

    user_note = metadata.get("user_note")
    if user_note:
        st.info(f"사용자 요청 메모: {user_note}")

    with st.expander("Raw Response"):
        st.json(plan_result)


def _render_comparison(previous: Dict[str, Any], current: Dict[str, Any]) -> None:
    prev_plan = previous.get("plan", {})
    curr_plan = current.get("plan", {})

    st.markdown("### 요약 비교")
    st.write(f"변경 전 메시지: {previous.get('message', '')}")
    st.write(f"변경 후 메시지: {current.get('message', '')}")

    prev_review = previous.get("review", {})
    curr_review = current.get("review", {})
    if prev_review or curr_review:
        st.markdown("### 리뷰 비교")
        cols = st.columns(2)
        with cols[0]:
            st.markdown("#### 변경 전")
            st.json(prev_review)
        with cols[1]:
            st.markdown("#### 변경 후")
            st.json(curr_review)

    st.markdown("### 일정 비교")
    cols = st.columns(2)
    with cols[0]:
        st.markdown("#### 변경 전 일정")
        st.markdown(prev_plan.get("itinerary_markdown", "_이전 일정 없음_"))
    with cols[1]:
        st.markdown("#### 변경 후 일정")
        st.markdown(curr_plan.get("itinerary_markdown", "_현재 일정 없음_"))


def _render_plan_result(plan_result: Dict[str, Any]) -> None:
    previous = st.session_state.get("previous_plan_result")
    if previous and previous.get("plan_id") == plan_result.get("plan_id"):
        tab_current, tab_compare = st.tabs(["최신 플랜", "이전 플랜과 비교"])
        with tab_current:
            _render_plan_details(plan_result)
        with tab_compare:
            _render_comparison(previous, plan_result)
    else:
        _render_plan_details(plan_result)


def _feedback_section(plan_result: Dict[str, Any], api_base: str) -> None:
    st.markdown("## 서비스 피드백")
    plan_id = plan_result.get("plan_id")
    if not plan_id:
        st.info("plan_id가 없어 피드백을 전송할 수 없습니다. 먼저 플랜을 생성하세요.")
        return

    with st.form("feedback_form", clear_on_submit=True):
        rating = st.slider("전체 만족도", min_value=1, max_value=5, value=5)
        target_stage = st.selectbox(
            "어느 부분에 대한 의견인가요?",
            options=["overall", "lodging", "itinerary", "review"],
            index=0,
        )
        comment = st.text_area("자유롭게 피드백을 남겨주세요", placeholder="좋았던 점, 아쉬웠던 점 등")
        submitted = st.form_submit_button("피드백 남기기")

    if submitted:
        payload = {
            "plan_id": plan_id,
            "rating": rating,
            "comment": comment or None,
            "target_stage": target_stage,
        }
        try:
            result = _safe_post(f"{api_base}/feedback", payload)
            st.success("피드백이 기록되었습니다. 감사합니다!")
            st.json(result)
        except RuntimeError as exc:
            st.error(str(exc))


def _rerun_section(plan_result: Dict[str, Any], api_base: str) -> None:
    st.markdown("## 수정 요청 & 재실행")
    plan_id = plan_result.get("plan_id")
    if not plan_id:
        st.info("plan_id가 없어 재실행을 요청할 수 없습니다.")
        return

    available_actions = plan_result.get("metadata", {}).get("available_actions") or DEFAULT_ACTIONS
    options = list(available_actions.items())

    with st.form("rerun_form", clear_on_submit=True):
        selected_key = st.selectbox(
            "어떤 작업을 다시 수행할까요?",
            options=[key for key, _ in options],
            format_func=lambda key: available_actions.get(key, {}).get("label", key),
        )
        st.caption(available_actions.get(selected_key, {}).get("description", ""))
        notes = st.text_area(
            "어떤 점을 반영해 드릴까요?",
            placeholder="예: 예산을 40만원 이하로 맞춰주세요 / 어린이 실내 체험 코스를 추가해주세요",
        )
        submitted = st.form_submit_button("재실행 요청")

    if submitted:
        action_meta = available_actions.get(selected_key, {})
        payload: Dict[str, Any] = {
            "stage": action_meta.get("stage", "full"),
            "user_action": selected_key,
        }
        if notes.strip():
            payload["notes"] = notes.strip()
        try:
            result = _call_with_stage_progress(
                f"{api_base}/plan/{plan_id}/retry",
                payload,
                plan_id,
                api_base,
            )
            st.success("재실행이 완료되었습니다.")
            st.session_state["previous_plan_result"] = plan_result
            st.session_state["last_plan_result"] = result
            rerun = getattr(st, "rerun", None) or getattr(st, "experimental_rerun", None)
            if callable(rerun):
                rerun()
        except RuntimeError as exc:
            st.error(str(exc))


def main() -> None:
    st.set_page_config(page_title="Trip A2A Planner", layout="wide")
    st.title("Trip A2A 멀티 에이전트 여행 플래너")

    with st.sidebar:
        st.header("API 설정")
        api_base = st.text_input("Master Agent API Base", value=DEFAULT_API_BASE)
        st.caption("예: http://localhost:6001")

    st.markdown("## 여행 요청 입력")
    with st.form("plan_form"):
        destination = st.text_input("여행지", value="서울, 대한민국")
        place_id = st.text_input("Place ID", value="")
        col1, col2 = st.columns(2)
        with col1:
            checkin = st.date_input("체크인 날짜")
        with col2:
            checkout = st.date_input("체크아웃 날짜")
        col3, col4, col5, col6 = st.columns(4)
        with col3:
            adults = st.number_input("성인", min_value=1, value=2)
        with col4:
            children = st.number_input("어린이", min_value=0, value=1)
        with col5:
            infants = st.number_input("유아", min_value=0, value=0)
        with col6:
            pets = st.number_input("반려동물", min_value=0, value=0)

        col7, col8 = st.columns(2)
        with col7:
            min_price = st.number_input("최소 1박 요금", min_value=0, value=0)
        with col8:
            max_price = st.number_input("최대 1박 요금", min_value=0, value=0)

        notes = st.text_area("추가 메모", placeholder="선호 일정, 이동 수단 등")

        submitted = st.form_submit_button("여행 플랜 생성")

    if submitted:
        plan_id = str(uuid.uuid4())
        payload = {
            "destination": destination,
            "place_id": place_id or None,
            "checkin": checkin.isoformat() if checkin else None,
            "checkout": checkout.isoformat() if checkout else None,
            "adults": adults,
            "children": children,
            "infants": infants,
            "pets": pets,
            "min_price": min_price or None,
            "max_price": max_price or None,
            "notes": notes or None,
        }
        headers = {"X-Plan-ID": plan_id}
        try:
            st.write(payload)
            result = _call_with_stage_progress(
                f"{api_base}/airbnb_search",
                payload,
                plan_id,
                api_base,
                headers=headers,
            )
            if "last_plan_result" in st.session_state:
                st.session_state["previous_plan_result"] = st.session_state["last_plan_result"]
            st.session_state["last_plan_result"] = result
            st.session_state["current_plan_id"] = result.get("plan_id", plan_id)
        except RuntimeError as exc:  # pragma: no cover - UI 오류 표시
            st.error(str(exc))

    plan_result = st.session_state.get("last_plan_result")
    if plan_result:
        _render_plan_result(plan_result)
        st.divider()
        _feedback_section(plan_result, api_base)
        st.divider()
        _rerun_section(plan_result, api_base)
    else:
        st.info("상단 폼에서 여행 정보를 입력하고 플랜 생성을 실행하세요.")


if __name__ == "__main__":
    main()
