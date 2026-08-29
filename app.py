"""Streamlit interface for the Lab 27 human approval workflow."""

from __future__ import annotations

import json
from typing import Any

import streamlit as st

from audit import read_audit_entries
from graph import CONFIDENCE_THRESHOLD, graph


def _init_session() -> None:
    defaults: dict[str, Any] = {
        "thread_id": None,
        "config": None,
        "last_state": None,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def _config_for(customer_id: str) -> dict[str, Any]:
    # Keep this config in session_state so Streamlit reruns continue the same
    # checkpoint instead of creating a new workflow thread.
    thread_id = f"customer-{customer_id}"
    st.session_state["thread_id"] = thread_id
    st.session_state["config"] = {"configurable": {"thread_id": thread_id}}
    return st.session_state["config"]


def _current_snapshot():
    config = st.session_state.get("config")
    if not config:
        return None
    return graph.get_state(config)


def _show_state(state: dict[str, Any]) -> None:
    st.subheader("Kết quả workflow")
    col1, col2 = st.columns(2)
    col1.metric("Proposed action", state.get("proposed_action", "—"))
    col2.metric(
        "Confidence",
        f"{state.get('confidence_score', 0.0):.2f}",
        help=f"Ngưỡng auto-execute: {CONFIDENCE_THRESHOLD:.2f}",
    )
    st.write("**Reasoning:**", state.get("reasoning", "—"))
    st.write("**Execution status:**", state.get("execution_status", "—"))
    if state.get("execution_message"):
        st.info(state["execution_message"])
    if state.get("executed_action"):
        st.write("**Executed action:**", state["executed_action"])
        st.json(state.get("executed_action_details") or {})


def _review_pending(snapshot) -> None:
    state = snapshot.values
    if "execute_high_risk_action" not in snapshot.next:
        return

    st.warning("Workflow đang tạm dừng và cần human approval.")
    st.subheader("Human review")
    st.write(f"**Customer:** {state.get('customer_id', '—')}")
    st.write(f"**Action:** `{state.get('proposed_action', '—')}`")
    st.write(f"**Confidence:** `{state.get('confidence_score', 0.0):.2f}`")
    st.write(f"**Reasoning:** {state.get('reasoning', '—')}")
    st.json(state.get("action_details") or {})

    with st.form("human_review_form"):
        reviewer_id = st.text_input("Reviewer ID", placeholder="reviewer-01")
        review_note = st.text_area("Review note (optional)")
        edited_action = st.text_input(
            "Edited action",
            value=state.get("proposed_action", ""),
            help="Chỉ dùng khi bấm Edit & Approve.",
        )
        proposed_details = state.get("action_details") or {}
        proposed_value = next(iter(proposed_details.values()), "")
        edited_value = st.text_input(
            "Edited value (optional)",
            value=str(proposed_value),
            help="Ví dụ: 20000000 cho amount hoặc 10 cho discount_percent.",
        )
        approve = st.form_submit_button("Approve")
        reject = st.form_submit_button("Reject")
        edit = st.form_submit_button("Edit & Approve")

    selected_decision = "approved" if approve else "rejected" if reject else "edited" if edit else None
    if not selected_decision:
        return
    if not reviewer_id.strip():
        st.error("Reviewer ID là bắt buộc.")
        return

    updates: dict[str, Any] = {
        "human_decision": selected_decision,
        "reviewer_id": reviewer_id.strip(),
        "review_note": review_note.strip() or None,
    }
    if selected_decision == "edited":
        if not edited_action.strip():
            st.error("Edited action không được để trống.")
            return
        updates["edited_action"] = edited_action.strip()
        details = dict(proposed_details)
        if details:
            key = next(iter(details))
            raw_value = edited_value.strip()
            try:
                details[key] = float(raw_value) if "." in raw_value else int(raw_value)
            except ValueError:
                st.error("Edited value phải là số khi action có giá trị số.")
                return
        updates["edited_action_details"] = details

    config = st.session_state["config"]
    graph.update_state(config, updates)
    graph.invoke(None, config)
    st.session_state["last_state"] = graph.get_state(config).values
    st.rerun()


def main() -> None:
    st.set_page_config(page_title="Lab 27 HITL", page_icon="🧭", layout="centered")
    _init_session()
    st.title("Lab 27 — Agent Human-in-the-Loop")
    st.caption("Rule-based churn-risk agent + LangGraph checkpoint + human approval")

    with st.sidebar:
        st.header("Customer input")
        with st.form("customer_form"):
            customer_id = st.text_input("Customer ID", value="C001")
            churn_probability = st.number_input(
                "Churn probability", min_value=0.0, max_value=1.0, value=0.50, step=0.01
            )
            monthly_spend = st.number_input("Monthly spend (VND)", min_value=0.0, value=5_000_000.0, step=500_000.0)
            months_inactive = st.number_input("Months inactive", min_value=0, value=1, step=1)
            credit_limit = st.number_input("Credit limit (VND)", min_value=0.0, value=30_000_000.0, step=1_000_000.0)
            run = st.form_submit_button("Run evaluation", type="primary")

        if st.button("Clear current workflow"):
            st.session_state["thread_id"] = None
            st.session_state["config"] = None
            st.session_state["last_state"] = None
            st.rerun()

    if run:
        if not customer_id.strip():
            st.error("Customer ID là bắt buộc.")
        else:
            config = _config_for(customer_id.strip())
            initial_state = {
                "customer_id": customer_id.strip(),
                "customer_data": {
                    "churn_probability": churn_probability,
                    "monthly_spend": monthly_spend,
                    "months_inactive": months_inactive,
                    "credit_limit": credit_limit,
                },
                "proposed_action": "",
                "confidence_score": 0.0,
                "reasoning": "",
                "human_decision": None,
                "reviewer_id": None,
                "execution_status": "started",
            }
            graph.invoke(initial_state, config)
            st.session_state["last_state"] = graph.get_state(config).values
            st.rerun()

    snapshot = _current_snapshot()
    if snapshot:
        _show_state(snapshot.values)
        _review_pending(snapshot)
        st.divider()
        st.subheader("Audit trail")
        entries = read_audit_entries()
        if entries:
            st.dataframe(entries, use_container_width=True, hide_index=True)
        else:
            st.caption("Chưa có audit entry.")

    with st.expander("Current checkpoint details"):
        if snapshot:
            st.write("Thread ID:", st.session_state.get("thread_id"))
            st.write("Next nodes:", list(snapshot.next))
            st.code(json.dumps(snapshot.values, ensure_ascii=False, indent=2, default=str), language="json")
        else:
            st.caption("Chạy một evaluation để tạo checkpoint.")


if __name__ == "__main__":
    main()

