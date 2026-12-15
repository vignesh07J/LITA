from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import ApprovalScope, RiskLevel, ToolDefinition
from agent.registry import ArgumentSpec, ToolRegistry
from agent.runtime_v3 import CodingAgentRuntimeV3, RuntimeReport
from agent.task_state_v3 import TaskState, TaskStatus
from security.approval import ApprovalRequest, request_approval


def registry_with(*items):
    registry = ToolRegistry()
    for name, handler, risk in items:
        registry.register(
            ToolDefinition(
                name,
                name,
                risk,
                ApprovalScope.NONE,
                risk is not RiskLevel.READ_ONLY,
                ("path",),
            ),
            handler,
            arguments=(ArgumentSpec("path"),),
        )
    return registry


class Provider:
    def __init__(self, actions):
        self.actions = list(actions)
        self.calls = 0

    def decide_next_action(self, context):
        self.calls += 1
        return self.actions.pop(0)


class RuntimeCancellationTests(unittest.TestCase):
    def test_cancellation_before_execution_skips_planning(self) -> None:
        cancelled = threading.Event()
        cancelled.set()
        provider = Provider([])
        events: list[dict] = []

        report = CodingAgentRuntimeV3(provider=provider).run(
            "Explain TCP",
            on_event=events.append,
            cancel_requested=cancelled.is_set,
        )

        self.assertEqual(report.status, TaskStatus.CANCELLED)
        self.assertEqual(provider.calls, 0)
        self.assertEqual(report.state.steps, [])
        self.assertEqual(events[-1]["type"], "task_cancelled")

    def test_cancellation_after_one_step_prevents_next_tool(self) -> None:
        cancelled = threading.Event()
        executed: list[str] = []

        def inspect(path):
            executed.append(path)
            cancelled.set()
            return "inspected"

        def delete(path):
            executed.append(f"delete:{path}")
            return "deleted"

        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Inspect first.",
                    tool="list_files",
                    arguments={"path": "first"},
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "This must not run.",
                    tool="delete_file",
                    arguments={"path": "important.py"},
                ),
            ]
        )
        registry = registry_with(
            ("list_files", inspect, RiskLevel.READ_ONLY),
            ("delete_file", delete, RiskLevel.DESTRUCTIVE),
        )

        report = CodingAgentRuntimeV3(
            provider=provider,
            registry=registry,
        ).run("Find project files", cancel_requested=cancelled.is_set)

        self.assertEqual(report.status, TaskStatus.CANCELLED)
        self.assertEqual(executed, ["first"])
        self.assertEqual(provider.calls, 1)

    def test_cancellation_while_waiting_for_approval_prevents_delete(self) -> None:
        cancelled = threading.Event()
        approval_started = threading.Event()
        executed: list[str] = []

        def approval_resolver(request):
            approval_started.set()
            cancelled.wait(timeout=2)
            return False

        def delete(path):
            if not request_approval(path, "old", ""):
                return "User rejected the proposed change."
            executed.append(path)
            return "deleted"

        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Delete a file.",
                    tool="delete_file",
                    arguments={"path": "important.py"},
                )
            ]
        )
        registry = registry_with(
            ("delete_file", delete, RiskLevel.DESTRUCTIVE),
        )
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            registry=registry,
            approval_resolver=approval_resolver,
        )
        report_holder: list[RuntimeReport] = []
        worker = threading.Thread(
            target=lambda: report_holder.append(
                runtime.run(
                    "Change important.py",
                    cancel_requested=cancelled.is_set,
                )
            )
        )

        worker.start()
        self.assertTrue(approval_started.wait(timeout=2))
        cancelled.set()
        worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(report_holder[0].status, TaskStatus.CANCELLED)
        self.assertEqual(executed, [])


class ServerCancellationWiringTests(unittest.TestCase):
    def test_cancellation_releases_waiting_web_approval_as_denied(self) -> None:
        from server import app as server_app

        task_id = "cancel-approval-test"
        session = server_app.TaskSession(task_id=task_id)
        session.connected = True
        record = server_app.TaskRecord(task_id=task_id, task="Change example.py")
        approval_emitted = threading.Event()
        outcome: list[bool] = []

        with patch.dict(server_app._tasks, {task_id: record}, clear=True), patch.dict(
            server_app._sessions,
            {task_id: session},
            clear=True,
        ), patch.object(server_app, "_save_history_record"), patch.object(
            server_app,
            "_emit_to_session",
            side_effect=lambda *args: approval_emitted.set(),
        ):
            worker = threading.Thread(
                target=lambda: outcome.append(
                    server_app.WebApprovalResolver(task_id)(
                        ApprovalRequest("example.py", "old", "new")
                    )
                )
            )
            worker.start()
            self.assertTrue(approval_emitted.wait(timeout=2))

            response = server_app.cancel_task(task_id)
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(response["status"], "cancelling")
        self.assertEqual(outcome, [False])

    def test_worker_passes_session_cancellation_signal_to_runtime(self) -> None:
        from server import app as server_app

        task_id = "cancel-wiring-test"
        session = server_app.TaskSession(task_id=task_id)
        session.cancel_event.set()
        record = server_app.TaskRecord(task_id=task_id, task="Explain TCP")
        state = TaskState("Explain TCP")
        state.cancel("Task cancelled by user.")
        report = RuntimeReport(
            TaskStatus.CANCELLED,
            "Task cancelled by user.",
            state,
        )
        runtime = Mock()
        runtime.run.return_value = report

        with patch.dict(server_app._tasks, {task_id: record}, clear=True), patch.dict(
            server_app._sessions,
            {task_id: session},
            clear=True,
        ), patch.object(
            server_app,
            "CodingAgentRuntimeV3",
            return_value=runtime,
        ), patch.object(server_app, "_save_history_record"), patch.object(
            server_app,
            "_close_session",
        ):
            server_app._run_task(task_id, record.task)

        self.assertTrue(runtime.run.call_args.kwargs["cancel_requested"]())
        self.assertEqual(record.status, "cancelled")

    def test_cancelled_worker_does_not_emit_completed_or_failed(self) -> None:
        from server import app as server_app

        task_id = "cancelled-terminal-event-test"
        session = server_app.TaskSession(task_id=task_id)
        record = server_app.TaskRecord(task_id=task_id, task="Explain TCP")
        state = TaskState(record.task)
        state.cancel("Task cancelled by user.")
        report = RuntimeReport(
            TaskStatus.CANCELLED,
            "Task cancelled by user.",
            state,
        )
        runtime = Mock()

        def run_with_cancel_event(*args, **kwargs):
            kwargs["on_event"](
                {
                    "type": "task_cancelled",
                    "status": "cancelled",
                    "summary": "Task cancelled by user.",
                    "success": False,
                }
            )
            return report

        runtime.run.side_effect = run_with_cancel_event
        emitted: list[dict] = []

        with patch.dict(server_app._tasks, {task_id: record}, clear=True), patch.dict(
            server_app._sessions,
            {task_id: session},
            clear=True,
        ), patch.object(
            server_app,
            "CodingAgentRuntimeV3",
            return_value=runtime,
        ), patch.object(server_app, "_save_history_record"), patch.object(
            server_app,
            "_close_session",
        ), patch.object(
            server_app,
            "_emit_to_session",
            side_effect=lambda _task_id, event: emitted.append(event),
        ):
            server_app._run_task(task_id, record.task)

        self.assertEqual(record.status, "cancelled")
        self.assertEqual([event["type"] for event in emitted], ["task_cancelled"])
        self.assertNotIn("task_completed", [event["type"] for event in emitted])
        self.assertNotIn("task_failed", [event["type"] for event in emitted])

    def test_cancel_task_returns_existing_status_for_terminal_task_without_session(self) -> None:
        from fastapi import HTTPException
        from server import app as server_app

        for term_status in ("completed", "failed", "blocked", "cancelled"):
            with self.subTest(status=term_status):
                task_id = f"terminal-cancel-{term_status}"
                record = server_app.TaskRecord(task_id=task_id, task="Do something")
                record.status = term_status

                # Session was already cleaned up (None in _sessions)
                with patch.dict(server_app._tasks, {task_id: record}, clear=True), patch.dict(
                    server_app._sessions, {}, clear=True
                ):
                    response = server_app.cancel_task(task_id)
                    self.assertEqual(response["task_id"], task_id)
                    self.assertEqual(response["status"], term_status)

    def test_cancel_task_returns_terminal_status_from_history_db_when_not_in_memory(self) -> None:
        from server import app as server_app

        task_id = "history-terminal-cancel"
        mock_history = {
            "task_id": task_id,
            "status": "blocked",
            "task": "A completed task",
        }

        with patch.dict(server_app._tasks, {}, clear=True), patch.dict(
            server_app._sessions, {}, clear=True
        ), patch.object(server_app, "_load_history_detail", return_value=mock_history):
            response = server_app.cancel_task(task_id)
            self.assertEqual(response["task_id"], task_id)
            self.assertEqual(response["status"], "blocked")

    def test_cancel_task_returns_404_for_genuinely_unknown_task_id(self) -> None:
        from fastapi import HTTPException
        from server import app as server_app

        with patch.dict(server_app._tasks, {}, clear=True), patch.dict(
            server_app._sessions, {}, clear=True
        ), patch.object(server_app, "_load_history_detail", return_value=None):
            with self.assertRaises(HTTPException) as ctx:
                server_app.cancel_task("nonexistent-task-id")
            self.assertEqual(ctx.exception.status_code, 404)
            self.assertEqual(ctx.exception.detail, "Unknown task_id.")
