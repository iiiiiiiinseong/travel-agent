"""Streamlit 기반 내부 운영/사용자 UI.

Master Agent REST API를 호출해 여행 플랜을 생성하고,
플랜 히스토리/리뷰/피드백을 한 화면에서 관리할 수 있도록 지원한다.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List

import requests
import streamlit as st


DEFAULT_API_BASE = os.getenv("MASTER_API_URL", "http://localhost:6001")

STAGE_HINTS = [
    "1. 여행 에이전트가 작업 플랜을 설계 중...",
    "2. 숙소 정보를 수집하는 중...",
    "3. 맞춤 일정을 구성하는 중...",
    "4. 여행 플랜을 검토하고 있습니다...",
    "5. 결과를 정리하는 중...",
]


def _safe_post(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        response = requests.post(url, json=payload, timeout=60)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:  # pragma: no cover - UI 피드백용
        raise RuntimeError(f"API 요청 실패: {exc}") from exc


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
        st.markdown(
            f"{idx}. {icon} **{label}** — {_format_duration(duration)}"
        )
        if message:
            st.caption(message)


def _render_plan_result(plan_result: Dict[str, Any]) -> None:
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
        col1, col2 = st.columns(2)
        with col1:
            st.markdown("### 요약")
            st.write(plan.get("summary", ""))
            st.markdown("### 숙소 리스트")
            st.json(plan.get("lodging", {}))
        with col2:
            st.markdown("### 여행 일정 (Markdown)")
            st.markdown(plan.get("itinerary_markdown", "_생성된 일정이 없습니다._"))

    review = plan_result.get("review")
    if review:
        st.markdown("### 리뷰")
        st.json(review)

    with st.expander("Raw Response"):
        st.json(plan_result)

    previous = st.session_state.get("previous_plan_result")
    if previous and previous.get("plan_id") == plan_result.get("plan_id"):
        with st.expander("이전 결과와 비교"):
            st.write("이전 실행 요약:")
            st.write(previous.get("message", ""))
            prev_review = previous.get("review", {})
            if prev_review:
                st.write(f"이전 리뷰 상태: {prev_review.get('status')} — {prev_review.get('summary')}")


def _feedback_form(plan_result: Dict[str, Any], api_base: str) -> None:
    st.markdown("---")
    st.subheader("피드백 & 재실행")

    plan_id = plan_result.get("plan_id")
    if not plan_id:
        st.info("plan_id가 없어 피드백을 전송할 수 없습니다. 먼저 플랜을 생성하세요.")
        return

    available_actions = plan_result.get("metadata", {}).get("available_actions", {})
    action_options = ["none"] + list(available_actions.keys())

    with st.form("feedback_form", clear_on_submit=True):
        rating = st.slider("평점", min_value=1, max_value=5, value=5)
        comment = st.text_area("피드백 메모", placeholder="무엇을 개선하면 좋을까요?")
        target_stage = st.selectbox(
            "어떤 부분에 대한 피드백인가요?",
            options=["overall", "lodging", "itinerary", "review"],
            index=0,
        )
        user_action = st.selectbox(
            "무엇을 바꾸고 싶나요?",
            options=action_options,
            format_func=lambda key: (
                "변경 없이 기록만 남길게요" if key == "none" else available_actions.get(key, {}).get("label", key)
            ),
            help="변경하고 싶은 항목을 고르면 해당 단계만 자동으로 다시 실행합니다.",
        )
        if user_action != "none":
            st.caption(available_actions.get(user_action, {}).get("description", ""))
        submitted = st.form_submit_button("피드백 전송")

        if submitted:
            payload = {
                "plan_id": plan_id,
                "rating": rating,
                "comment": comment or None,
                "target_stage": target_stage,
            }
            if user_action != "none":
                payload["user_action"] = user_action

            result = _safe_post(f"{api_base}/feedback", payload)
            st.success("피드백이 기록되었습니다.")
            st.json(result)
            if "plan" in result:
                st.session_state["previous_plan_result"] = plan_result
                st.session_state["last_plan_result"] = result["plan"]

    st.markdown("#### 단계별 재실행")
    stage = st.selectbox(
        "재실행할 단계 선택",
        options=["full", "action_plan", "lodging", "itinerary", "review"],
        help="엔지니어용 고급 설정입니다. 사용자 액션이 아닌 경우에만 사용하세요.",
    )
    if st.button("재실행 실행"):
        result = _safe_post(
            f"{api_base}/plan/{plan_id}/retry",
            {"stage": stage},
        )
        st.success(f"{stage} 재실행 완료")
        st.json(result)
        st.session_state["previous_plan_result"] = plan_result
        st.session_state["last_plan_result"] = result


def main() -> None:
    st.set_page_config(page_title="Trip A2A Planner", layout="wide")
    st.title("Trip A2A 멀티 에이전트 여행 플래너")

    with st.sidebar:
        st.header("API 설정")
        api_base = st.text_input("Master Agent API Base", value=DEFAULT_API_BASE)
        st.caption("예: http://localhost:6001")

    st.markdown("## 여행 요청 입력")
    with st.form("plan_form"):
        location = st.text_input("여행지", value="서울, 대한민국")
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
        payload = {
            "location": location,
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

        stage_placeholder = st.empty()
        stage_placeholder.markdown("\n".join(STAGE_HINTS))

        with st.spinner("플랜 생성 중..."):
            try:
                result = _safe_post(f"{api_base}/plan", payload)
                if "last_plan_result" in st.session_state:
                    st.session_state["previous_plan_result"] = st.session_state["last_plan_result"]
                st.session_state["last_plan_result"] = result
                st.success("여행 플랜이 생성되었습니다.")
            except RuntimeError as exc:  # pragma: no cover - UI 오류 표시
                st.error(str(exc))
            finally:
                stage_placeholder.empty()

    plan_result = st.session_state.get("last_plan_result")
    if plan_result:
        _render_plan_result(plan_result)
        _feedback_form(plan_result, api_base)
    else:
        st.info("상단 폼에서 여행 정보를 입력하고 플랜 생성을 실행하세요.")


if __name__ == "__main__":
    main()
