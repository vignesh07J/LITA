"""Append-only structured audit logging for real and synthetic V3 events."""
from __future__ import annotations
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from security.permissions import PROJECT_ROOT


logger = logging.getLogger(__name__)

@dataclass(frozen=True)
class AuditEvent:
    event_type: str
    step_id: int | None = None
    tool: str | None = None
    arguments: dict[str, Any] | None = None
    status: str | None = None
    result: str | None = None
    approval_status: str | None = None
    approval_id: str | None = None
    decision: str | None = None
    duration_ms: int | None = None
    synthetic: bool = False

class AuditLogger:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or PROJECT_ROOT / "logs" / "agent-audit.jsonl"
        self.last_error: OSError | None = None

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._report_failure(error)

    def record(self, event: AuditEvent) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **asdict(event),
        }

        try:
            with self.path.open("a", encoding="utf-8") as output:
                output.write(
                    json.dumps(payload, ensure_ascii=False, default=str)
                    + "\n"
                )
        except OSError as error:
            self._report_failure(error)

    def _report_failure(self, error: OSError) -> None:
        self.last_error = error
        logger.warning(
            "Audit event was not persisted to %s: %s",
            self.path,
            error,
        )

    def record_step(
        self,
        *,
        event_type: str,
        step_id: int,
        tool: str | None,
        arguments: dict[str, Any] | None,
        status: str,
        result: str,
        approval_status: str,
        approval_id: str | None = None,
        decision: str | None = None,
        duration_ms: int = 0,
        synthetic: bool = False,
    ) -> None:
        self.record(
            AuditEvent(
                event_type=event_type,
                step_id=step_id,
                tool=tool,
                arguments=arguments,
                status=status,
                result=result,
                approval_status=approval_status,
                approval_id=approval_id,
                decision=decision,
                duration_ms=duration_ms,
                synthetic=synthetic,
            )
        )

    def write(self, event: str, **fields: Any) -> None:
        """Backward-compatible adapter for V2 while V3 is introduced."""
        self.record(
            AuditEvent(
                event_type=event,
                step_id=fields.get("step"),
                tool=fields.get("tool"),
                arguments=fields.get("arguments"),
                status=fields.get("status"),
                result=str(fields.get("message") or fields.get("result") or ""),
                approval_status=fields.get("approval_status"),
                approval_id=fields.get("approval_id"),
                decision=fields.get("decision"),
                duration_ms=fields.get("duration_ms"),
                synthetic=bool(fields.get("synthetic", False)),
            )
        )
