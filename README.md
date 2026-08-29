# Day27 Human-in-the-Loop

## Overview

Đây là bài Lab 27: một rule-based churn-risk agent đề xuất hành động, LangGraph áp dụng confidence routing và hard policy, sau đó tạm dừng workflow để human Approve, Reject hoặc Edit action.

Lab không gọi LLM/API thật nên không cần API key.

## Architecture

```text
Customer data
    -> evaluate_customer
    -> route_action (hard policy trước, confidence sau)
       -> execute_low_risk_action -> END
       -> interrupt_before execute_high_risk_action
          -> human update_state -> resume
          -> execute_high_risk_action -> END
```

`MemorySaver` giữ checkpoint theo `thread_id`, vì vậy state không mất trong lúc chờ reviewer. `interrupt_before=["execute_high_risk_action"]` dừng graph ngay trước hành động high-risk.

## Project Structure

- `models.py`: Pydantic `AuditEntry`.
- `graph.py`: `GraphState`, agent reasoning, routing, execution nodes và compiled graph.
- `audit.py`: đọc và append JSON audit log.
- `app.py`: Streamlit UI và logic resume.
- `test_graph.py`: test schema, routing, interrupt, persistence, Approve/Reject/Edit và audit append.
- `audit_log.json`: audit trail của demo.

## Installation

Python 3.10+ được yêu cầu.

```bash
python -m venv .venv
# Windows PowerShell
.venv\\Scripts\\Activate.ps1
pip install -r requirements.txt
```

## Run Streamlit

```bash
streamlit run app.py
```

Nhập customer data ở sidebar rồi bấm `Run evaluation`. Với pending high-risk workflow, nhập `Reviewer ID` và chọn:

- `Approve`: thực thi proposed action.
- `Reject`: chuyển trạng thái thành `aborted`, không thực thi action.
- `Edit & Approve`: lưu action/value đã sửa rồi thực thi giá trị mới.

App giữ `thread_id = customer-{customer_id}` trong `st.session_state`, nên Streamlit rerun vẫn đọc đúng checkpoint.

## Run Tests

```bash
pytest -v
```

## GraphState

State có các field chính: `customer_id`, `proposed_action`, `confidence_score`, `reasoning`, `human_decision`, cùng customer data, action details, reviewer và execution result.

## Agent Reasoning

`evaluate_customer(state)` chỉ phân tích và trả về `proposed_action`, `confidence_score` và `reasoning`; node này không thực thi hành động.

Quy tắc mock agent:

| Điều kiện | Action | Confidence |
|---|---|---:|
| churn >= 0.85 và monthly spend >= 10,000,000 VND | `increase_credit_limit` | 0.95 |
| churn >= 0.70 | `offer_discount` | 0.82 |
| churn >= 0.40 | `send_email` | 0.90 |
| churn < 0.40 | `no_action` | 0.92 |

## Confidence Routing and Hard Policy Rules

Threshold là `0.85`. `increase_credit_limit`, `close_account` và `change_customer_tier` luôn đi vào human review, kể cả confidence `0.99`. Chỉ action không nằm trong hard-risk list và có confidence từ `0.85` trở lên mới auto-execute.

## Human Review Flow

Sau khi route vào high-risk path, graph đang pending trước `execute_high_risk_action`. Streamlit đọc `graph.get_state(config)`, cập nhật `human_decision` bằng `graph.update_state(config, ...)`, rồi gọi `graph.invoke(None, config)` để resume cùng thread.

## Audit Trail

Audit được lưu tại `audit_log.json`. Auto-execute ghi `auto_executed` trong `execute_low_risk_action`; Approve, Reject và Edit ghi đúng một entry trong `execute_high_risk_action`. File được đọc, append và ghi lại toàn bộ danh sách nên không overwrite lịch sử cũ.

Production nên thay JSON bằng database/event log append-only có concurrency control.

## Demo Scenarios

1. `C001`, churn `0.50`: `send_email`, confidence `0.90`, auto-execute.
2. Churn `0.82` nếu kiểm thử trực tiếp với `send_email`: human review vì confidence dưới threshold.
3. Churn `0.90`, monthly spend `20,000,000`: `increase_credit_limit`, confidence `0.95`, luôn interrupt; thử lần lượt Approve, Reject và Edit amount thành `20,000,000`.

## Limitations

Đây là demo giáo dục: agent dùng rule cố định, JSON audit chưa phải storage production, và chưa có authentication/authorization cho reviewer.

