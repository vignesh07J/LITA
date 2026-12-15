from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.actions import ActionKind, AgentAction
from agent.capabilities import Capability
from agent.capability_router import CapabilityRouter
from agent.contracts import ApprovalScope, RiskLevel, ToolDefinition
from agent.registry import ArgumentSpec, ToolRegistry
from agent.runtime_v3 import CodingAgentRuntimeV3
from security.audit import AuditEvent, AuditLogger


class AuditLoggerTests(unittest.TestCase):
    def test_record_persists_existing_event_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "audit.jsonl"
            logger = AuditLogger(path)

            logger.record(
                AuditEvent(
                    event_type="tool_executed",
                    step_id=3,
                    tool="read_file",
                    arguments={"path": "example.py"},
                    status="progress",
                    result="Read file.",
                    approval_status="not_required",
                    duration_ms=12,
                    synthetic=False,
                )
            )

            payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertIn("timestamp", payload)
        self.assertEqual(payload["event_type"], "tool_executed")
        self.assertEqual(payload["step_id"], 3)
        self.assertEqual(payload["arguments"], {"path": "example.py"})
        self.assertIsNone(logger.last_error)

    def test_record_reports_filesystem_failure_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            logger = AuditLogger(Path(tmp) / "audit.jsonl")

            with patch.object(
                Path,
                "open",
                side_effect=PermissionError("audit access denied"),
            ):
                with self.assertLogs("security.audit", level="WARNING") as logs:
                    logger.record(AuditEvent(event_type="task_started"))

        self.assertIsInstance(logger.last_error, PermissionError)
        self.assertIn("was not persisted", logs.output[0])
        self.assertIn("audit access denied", logs.output[0])


class AuditFailureRuntimeSafetyTests(unittest.TestCase):
    def test_audit_failure_does_not_bypass_capability_denial(self) -> None:
        invoked: list[str] = []
        registry = ToolRegistry()
        registry.register(
            ToolDefinition(
                "delete_file",
                "Delete a workspace file.",
                RiskLevel.DESTRUCTIVE,
                ApprovalScope.CHANGE,
                True,
                ("path",),
            ),
            lambda path: invoked.append(path) or "deleted",
            arguments=(ArgumentSpec("path"),),
        )

        class Provider:
            def decide_next_action(self, context):
                return AgentAction(
                    ActionKind.TOOL,
                    "Attempt a denied deletion.",
                    tool="delete_file",
                    arguments={"path": "important.py"},
                )

        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditLogger(Path(tmp) / "audit.jsonl")

            with patch.object(
                Path,
                "open",
                side_effect=PermissionError("audit access denied"),
            ):
                with self.assertLogs("security.audit", level="WARNING"):
                    report = CodingAgentRuntimeV3(
                        provider=Provider(),
                        registry=registry,
                        audit=audit,
                    ).run("Explain TCP")

        self.assertEqual(report.status.value, "blocked")
        self.assertEqual(invoked, [])
        self.assertIsInstance(audit.last_error, PermissionError)
        self.assertEqual(
            CapabilityRouter().classify("Explain TCP").capability,
            Capability.ANSWER,
        )
