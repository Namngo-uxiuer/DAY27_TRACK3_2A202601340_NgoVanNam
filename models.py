"""Data models used by the Lab 27 workflow."""

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AuditEntry(BaseModel):
    """One immutable-looking record in the append-only audit trail."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    agent_id: str
    action: str
    confidence: float = Field(ge=0.0, le=1.0)
    reviewer_id: str | None = None
    decision: str
    customer_id: str = ""
    reasoning: str = ""
    action_details: dict[str, Any] = Field(default_factory=dict)

