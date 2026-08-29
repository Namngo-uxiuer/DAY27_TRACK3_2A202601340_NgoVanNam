from pathlib import Path
from uuid import uuid4

import pytest

import audit
from graph import (
    CONFIDENCE_THRESHOLD,
    GraphState,
    build_graph,
    evaluate_customer,
    route_action,
)
from models import AuditEntry


def customer_state(
    customer_id: str = "C001",
    churn_probability: float = 0.50,
    monthly_spend: float = 5_000_000,
) -> GraphState:
    return {
        "customer_id": customer_id,
        "customer_data": {
            "churn_probability": churn_probability,
            "monthly_spend": monthly_spend,
            "months_inactive": 1,
            "credit_limit": 30_000_000,
        },
        "proposed_action": "",
        "confidence_score": 0.0,
        "reasoning": "",
        "human_decision": None,
    }


@pytest.fixture
def isolated_audit(monkeypatch: pytest.MonkeyPatch):
    """Use a workspace-local temp file so tests do not depend on OS temp ACLs."""

    path = Path(__file__).with_name(f".test-audit-{uuid4().hex}.json")
    path.write_text("[]\n", encoding="utf-8")
    monkeypatch.setattr(audit, "AUDIT_LOG_PATH", path)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def test_graph_state_and_agent_output() -> None:
    result = evaluate_customer(customer_state(churn_probability=0.55))
    required = {"customer_id", "proposed_action", "confidence_score", "reasoning", "human_decision"}
    full_state = {**customer_state(churn_probability=0.55), **result}
    assert required <= full_state.keys()
    assert result["proposed_action"] == "send_email"
    assert 0.0 <= result["confidence_score"] <= 1.0
    assert "0.55" in result["reasoning"]


def test_audit_entry_validates_confidence_range() -> None:
    with pytest.raises(ValueError):
        AuditEntry(agent_id="agent", action="send_email", confidence=1.01, decision="x")
    with pytest.raises(ValueError):
        AuditEntry(agent_id="agent", action="send_email", confidence=-0.01, decision="x")


def test_route_hard_rule_has_priority_over_confidence() -> None:
    assert route_action({"proposed_action": "increase_credit_limit", "confidence_score": 0.99}) == "human_review"
    assert route_action({"proposed_action": "send_email", "confidence_score": 0.90}) == "auto_execute"
    assert route_action({"proposed_action": "send_email", "confidence_score": 0.82}) == "human_review"
    assert route_action({"proposed_action": "offer_discount", "confidence_score": 0.82}) == "human_review"
    assert CONFIDENCE_THRESHOLD == 0.85


def test_auto_execute_and_audit(isolated_audit: Path) -> None:
    workflow = build_graph()
    config = {"configurable": {"thread_id": "test-auto"}}
    workflow.invoke(customer_state(churn_probability=0.50), config)
    snapshot = workflow.get_state(config)
    assert snapshot.values["proposed_action"] == "send_email"
    assert snapshot.values["execution_status"] == "executed"
    assert snapshot.values["executed_action"] == "send_email"
    assert snapshot.next == ()
    entries = audit.read_audit_entries(isolated_audit)
    assert len(entries) == 1
    assert entries[0]["decision"] == "auto_executed"


def test_high_risk_interrupt_persists_state(isolated_audit: Path) -> None:
    workflow = build_graph()
    config = {"configurable": {"thread_id": "test-interrupt"}}
    workflow.invoke(customer_state(churn_probability=0.90, monthly_spend=20_000_000), config)
    snapshot = workflow.get_state(config)
    assert "execute_high_risk_action" in snapshot.next
    assert snapshot.values["customer_id"] == "C001"
    assert snapshot.values["proposed_action"] == "increase_credit_limit"
    assert snapshot.values["execution_status"] == "awaiting_route"
    assert audit.read_audit_entries(isolated_audit) == []


def test_approve_resumes_and_executes(isolated_audit: Path) -> None:
    workflow = build_graph()
    config = {"configurable": {"thread_id": "test-approve"}}
    workflow.invoke(customer_state(churn_probability=0.90, monthly_spend=20_000_000), config)
    workflow.update_state(config, {"human_decision": "approved", "reviewer_id": "reviewer-01"})
    workflow.invoke(None, config)
    state = workflow.get_state(config).values
    assert state["execution_status"] == "executed"
    assert state["executed_action"] == "increase_credit_limit"
    assert audit.read_audit_entries(isolated_audit)[0]["decision"] == "approved"


def test_reject_resumes_and_aborts(isolated_audit: Path) -> None:
    workflow = build_graph()
    config = {"configurable": {"thread_id": "test-reject"}}
    workflow.invoke(customer_state(churn_probability=0.90, monthly_spend=20_000_000), config)
    workflow.update_state(config, {"human_decision": "rejected", "reviewer_id": "reviewer-02"})
    workflow.invoke(None, config)
    state = workflow.get_state(config).values
    assert state["execution_status"] == "aborted"
    assert state["executed_action"] is None
    assert audit.read_audit_entries(isolated_audit)[0]["decision"] == "rejected"


def test_edit_resumes_with_new_value(isolated_audit: Path) -> None:
    workflow = build_graph()
    config = {"configurable": {"thread_id": "test-edit"}}
    workflow.invoke(customer_state(churn_probability=0.90, monthly_spend=20_000_000), config)
    workflow.update_state(
        config,
        {
            "human_decision": "edited",
            "reviewer_id": "reviewer-03",
            "edited_action": "increase_credit_limit",
            "edited_action_details": {"amount": 20_000_000, "currency": "VND"},
        },
    )
    workflow.invoke(None, config)
    state = workflow.get_state(config).values
    assert state["execution_status"] == "executed"
    assert state["executed_action_details"]["amount"] == 20_000_000
    assert audit.read_audit_entries(isolated_audit)[0]["action_details"]["amount"] == 20_000_000


def test_audit_append_does_not_overwrite() -> None:
    path = Path(__file__).with_name(f".test-audit-{uuid4().hex}.json")
    first = AuditEntry(agent_id="agent", action="send_email", confidence=0.90, decision="auto_executed")
    second = AuditEntry(agent_id="agent", action="offer_discount", confidence=0.82, decision="rejected")
    try:
        audit.append_audit_entry(first, path)
        audit.append_audit_entry(second, path)
        entries = audit.read_audit_entries(path)
        assert len(entries) == 2
        assert entries[0]["action"] == "send_email"
        assert entries[1]["action"] == "offer_discount"
    finally:
        path.unlink(missing_ok=True)
