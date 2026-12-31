from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from src.schemas import FindingStage, Severity


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class Finding:
    code: str
    severity: Severity
    message: str
    stage: FindingStage
    source_ref: dict[str, Any] | None = None
    entity_ref: dict[str, Any] | None = None
    observed_value: Any = None
    expected_value: Any = None
    difference_value: int | float | None = None
    rules_hash: str | None = None
    created_at: str = field(default_factory=_utc_now)
    resolution_status: str | None = None
    resolution_note: str | None = None
