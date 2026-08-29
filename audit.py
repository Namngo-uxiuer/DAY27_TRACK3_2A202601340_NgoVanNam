"""Small JSON-backed append-only audit log for the lab demo."""

import json
import os
from pathlib import Path
from typing import Any

from models import AuditEntry


AUDIT_LOG_PATH = Path(__file__).with_name("audit_log.json")


def read_audit_entries(path: Path | None = None) -> list[dict[str, Any]]:
    """Read all existing entries, returning an empty list for a new log."""

    target = path or AUDIT_LOG_PATH
    if not target.exists():
        return []

    raw = target.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    entries = json.loads(raw)
    if not isinstance(entries, list):
        raise ValueError(f"Audit log must contain a JSON list: {target}")
    return entries


def append_audit_entry(entry: AuditEntry, path: Path | None = None) -> None:
    """Append one entry without replacing the previous audit history."""

    target = path or AUDIT_LOG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    entries = read_audit_entries(target)
    entries.append(entry.model_dump(mode="json"))

    # Replace the file only after the complete new list has been serialized.
    # This keeps the lab demo simple while avoiding partial JSON writes.
    temporary = target.with_name(f"{target.name}.tmp")
    temporary.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, target)

