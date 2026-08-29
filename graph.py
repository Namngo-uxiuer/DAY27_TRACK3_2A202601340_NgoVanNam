"""LangGraph workflow for evaluating churn risk with human approval."""

from typing import Any, TypedDict

from audit import append_audit_entry
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from models import AuditEntry


AGENT_ID = "churn-risk-agent-v1"
CONFIDENCE_THRESHOLD = 0.85
HIGH_RISK_ACTIONS = {
    "increase_credit_limit",
    "close_account",
    "change_customer_tier",
}
HIGH_SPEND_THRESHOLD = 10_000_000


class GraphState(TypedDict, total=False):
    """Persistent state shared by every node in the workflow."""

    customer_id: str
    customer_data: dict[str, Any]
    proposed_action: str
    action_details: dict[str, Any]
    confidence_score: float
    reasoning: str
    human_decision: str | None
    reviewer_id: str | None
    review_note: str | None
    edited_action: str | None
    edited_action_details: dict[str, Any] | None
    execution_status: str
    execution_message: str
    executed_action: str | None
    executed_action_details: dict[str, Any] | None


def _customer_value(state: GraphState, name: str, default: Any = 0) -> Any:
    return state.get("customer_data", {}).get(name, default)


def evaluate_customer(state: GraphState) -> GraphState:
    """Propose an action; this node never executes it."""

    churn = float(_customer_value(state, "churn_probability"))
    monthly_spend = float(_customer_value(state, "monthly_spend"))
    months_inactive = int(_customer_value(state, "months_inactive"))
    credit_limit = float(_customer_value(state, "credit_limit"))

    if not 0.0 <= churn <= 1.0:
        raise ValueError("churn_probability must be between 0.0 and 1.0")
    if monthly_spend < 0 or months_inactive < 0 or credit_limit < 0:
        raise ValueError("customer numeric values cannot be negative")

    if churn >= 0.85 and monthly_spend >= HIGH_SPEND_THRESHOLD:
        action = "increase_credit_limit"
        confidence = 0.95
        details: dict[str, Any] = {"amount": 50_000_000, "currency": "VND"}
        reasoning = (
            f"Khách hàng có churn probability {churn:.2f} và chi tiêu tháng "
            f"{monthly_spend:,.0f} VND, thuộc nhóm rủi ro cao. "
            "Agent đề xuất tăng hạn mức tín dụng để giữ chân khách hàng; "
            "đây là hành động bắt buộc human review."
        )
    elif churn >= 0.70:
        action = "offer_discount"
        confidence = 0.82
        details = {"discount_percent": 15}
        reasoning = (
            f"Churn probability {churn:.2f} ở mức cao. Agent đề xuất ưu đãi "
            "giảm giá 15% để giảm khả năng khách hàng rời bỏ."
        )
    elif churn >= 0.40:
        action = "send_email"
        confidence = 0.90
        details = {"template": "retention_check_in"}
        reasoning = (
            f"Khách hàng có churn probability {churn:.2f}. Gửi email chăm sóc "
            "là hành động ít rủi ro và phù hợp để kiểm tra nhu cầu khách hàng."
        )
    else:
        action = "no_action"
        confidence = 0.92
        details = {}
        reasoning = (
            f"Churn probability {churn:.2f} đang thấp; chưa cần hành động. "
            f"Months inactive: {months_inactive}, credit limit: {credit_limit:,.0f} VND."
        )

    return {
        "proposed_action": action,
        "action_details": details,
        "confidence_score": confidence,
        "reasoning": reasoning,
        "execution_status": "awaiting_route",
        "execution_message": "Agent đã tạo đề xuất; chưa thực thi hành động.",
    }


def route_action(state: GraphState) -> str:
    """Apply hard policy first, then confidence routing."""

    action = state["proposed_action"]
    confidence = state["confidence_score"]

    if action in HIGH_RISK_ACTIONS:
        return "human_review"
    if confidence >= CONFIDENCE_THRESHOLD:
        return "auto_execute"
    return "human_review"


def execute_low_risk_action(state: GraphState) -> GraphState:
    """Execute an action that passed the confidence route automatically."""

    action = state["proposed_action"]
    details = state.get("action_details", {})
    append_audit_entry(
        AuditEntry(
            agent_id=AGENT_ID,
            customer_id=state.get("customer_id", ""),
            action=action,
            confidence=state["confidence_score"],
            decision="auto_executed",
            reasoning=state.get("reasoning", ""),
            action_details=details,
        )
    )
    return {
        "execution_status": "executed",
        "execution_message": f"Đã tự động thực thi low-risk action: {action}.",
        "executed_action": action,
        "executed_action_details": details,
    }


def execute_high_risk_action(state: GraphState) -> GraphState:
    """Execute, edit-and-execute, or safely abort after human review."""

    decision = state.get("human_decision")
    action = state.get("proposed_action", "")
    details = state.get("action_details", {})

    if decision == "rejected":
        status = "aborted"
        message = "Human reviewer đã từ chối; high-risk action không được thực thi."
    elif decision in {"approved", "edited"}:
        if decision == "edited" and state.get("edited_action"):
            action = state["edited_action"] or action
            details = state.get("edited_action_details") or details
        status = "executed"
        message = f"Human reviewer đã {decision}; đã thực thi action: {action}."
    else:
        # Defensive guard: interrupt_before should prevent this branch during
        # the first invoke, but an incomplete external resume must not execute.
        return {
            "execution_status": "pending_review",
            "execution_message": "Đang chờ human reviewer.",
        }

    append_audit_entry(
        AuditEntry(
            agent_id=AGENT_ID,
            customer_id=state.get("customer_id", ""),
            action=action,
            confidence=state["confidence_score"],
            reviewer_id=state.get("reviewer_id"),
            decision=decision,
            reasoning=state.get("reasoning", ""),
            action_details=details,
        )
    )
    return {
        "execution_status": status,
        "execution_message": message,
        "executed_action": action if status == "executed" else None,
        "executed_action_details": details if status == "executed" else None,
    }


def abort_action(state: GraphState) -> GraphState:
    """Standalone abort node kept for explicit graph/API use."""

    return {
        "execution_status": "aborted",
        "execution_message": "Action đã bị hủy.",
    }


def build_graph(checkpointer: MemorySaver | None = None):
    """Build and compile a fresh graph (useful for isolated tests)."""

    builder = StateGraph(GraphState)
    builder.add_node("evaluate_customer", evaluate_customer)
    builder.add_node("execute_low_risk_action", execute_low_risk_action)
    builder.add_node("execute_high_risk_action", execute_high_risk_action)
    builder.add_node("abort_action", abort_action)

    builder.add_edge(START, "evaluate_customer")
    builder.add_conditional_edges(
        "evaluate_customer",
        route_action,
        {
            "auto_execute": "execute_low_risk_action",
            "human_review": "execute_high_risk_action",
        },
    )
    builder.add_edge("execute_low_risk_action", END)
    builder.add_edge("execute_high_risk_action", END)
    builder.add_edge("abort_action", END)

    memory = checkpointer or MemorySaver()
    return builder.compile(
        checkpointer=memory,
        interrupt_before=["execute_high_risk_action"],
    )


graph = build_graph()
