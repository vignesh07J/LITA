"""FastAPI adapter between the Lita UI and CodingAgentRuntimeV3.

The HTTP task endpoints remain compatible with the existing UI. A task-scoped
thread-safe event queue is added for live progress over WebSocket.

Runtime V3 remains synchronous and is executed in the existing one-worker
ThreadPoolExecutor. Each task gets a fresh CodingAgentRuntimeV3 instance so
mutable per-run guards such as RepetitionGuard and RecoveryManager cannot
bleed across tasks.

Approval prompts use the task's WebSocket when this adapter runs Runtime V3.
CLI callers retain the terminal resolver.

Task cancellation is cooperative: the UI signals a task-scoped cancel event,
and Runtime V3 stops at the next safe execution boundary.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from agent.runtime_v3 import CodingAgentRuntimeV3
from core.conversation import default_conversation_store
from security.approval import ApprovalRequest
from server.serializers import serialize_state


BACKEND_VERSION = "0.3.2-reliability-phase1"
BUILD_TIMESTAMP = "2026-10-19T18:30:00Z"

app = FastAPI(title="Lita Adapter", version=BACKEND_VERSION)


# The Vite dev server (lita-ui/vite.config.ts) runs on 1420; "tauri://localhost"
# is the origin Tauri's webview uses once this is packaged as a desktop app.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "tauri://localhost",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)


_executor = ThreadPoolExecutor(max_workers=1)


@dataclass
class TaskRecord:
    task_id: str
    task: str
    status: str = "queued"
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    result: dict[str, Any] | None = None
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    conversation_id: str | None = None


@dataclass
class TaskSession:
    task_id: str
    events: Queue[dict[str, Any]] = field(
        default_factory=lambda: Queue(maxsize=1000)
    )
    worker_started: bool = False
    connected: bool = False
    closed: bool = False
    cancel_event: Event = field(default_factory=Event)
    pending_approvals: dict[str, "PendingApproval"] = field(
        default_factory=dict
    )


@dataclass
class PendingApproval:
    request: dict[str, Any]
    resolved: Event = field(default_factory=Event)
    approved: bool | None = None
    decision: str | None = None


class WebApprovalResolver:
    """Synchronously wait for a decision from this task's WebSocket client."""

    TIMEOUT_SECONDS = 300

    def __init__(self, task_id: str) -> None:
        self.task_id = task_id

    def __call__(self, approval: ApprovalRequest) -> bool:
        approval_id = getattr(approval, "id", None) or uuid.uuid4().hex

        request: dict[str, Any] = {
            "id": approval_id,
            "kind": approval.kind,
            "title": approval.title,
        }

        if approval.kind == "command":
            request["command"] = approval.new_content
        else:
            request["path"] = approval.title
            request["diff"] = approval.diff

        pending = PendingApproval(request)

        # Allow a short grace period for the frontend WebSocket to connect if task just started
        for _ in range(30):
            with _tasks_lock:
                session = _sessions.get(self.task_id)
                if session is None or session.closed:
                    approval.decision = "disconnected"
                    return False
                if session.cancel_event.is_set():
                    approval.decision = "cancelled"
                    return False
                if session.connected:
                    break
            time.sleep(0.1)

        approval_event = {
            "type": "approval_required",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "task_id": self.task_id,
            "approval_id": approval_id,
            "status": "blocked",
            "summary": "Waiting for your approval.",
            "request": request,
        }

        with _tasks_lock:
            session = _sessions.get(self.task_id)

            if session is None or session.closed or not session.connected:
                approval.decision = "disconnected"
                return False

            if session.cancel_event.is_set():
                approval.decision = "cancelled"
                return False

            session.pending_approvals[approval_id] = pending

            current_record = _tasks.get(self.task_id)
            if current_record is not None:
                current_record.events.append(approval_event)

        _emit_to_session(
            self.task_id,
            approval_event,
        )

        if not pending.resolved.wait(self.TIMEOUT_SECONDS):
            with _tasks_lock:
                session = _sessions.get(self.task_id)

                if (
                    session is not None
                    and session.pending_approvals.get(approval_id) is pending
                ):
                    session.pending_approvals.pop(approval_id, None)

            approval.decision = "timed_out"
            return False

        with _tasks_lock:
            session = _sessions.get(self.task_id)

            if session is not None:
                session.pending_approvals.pop(approval_id, None)

        if session is not None and session.cancel_event.is_set():
            approval.decision = "cancelled"
            return False

        approval.decision = pending.decision or ("approved" if pending.approved is True else "rejected")
        return pending.approved is True


_tasks: dict[str, TaskRecord] = {}
_sessions: dict[str, TaskSession] = {}
_tasks_lock = Lock()


_HISTORY_DB = (
    Path(__file__).resolve().parent.parent
    / ".lita"
    / "history.db"
)


@contextmanager
def _history_connection() -> Iterator[sqlite3.Connection]:
    """Yield a history transaction and close its connection afterwards."""
    connection = sqlite3.connect(_HISTORY_DB)
    try:
        yield connection
        connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def _init_history_db() -> None:
    _HISTORY_DB.parent.mkdir(parents=True, exist_ok=True)

    with _history_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_history (
                task_id TEXT PRIMARY KEY,
                task TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                completed_at TEXT,
                result_json TEXT,
                error TEXT,
                events_json TEXT
            )
            """
        )

        columns = {
            row[1]
            for row in connection.execute(
                "PRAGMA table_info(task_history)"
            ).fetchall()
        }

        if "events_json" not in columns:
            connection.execute(
                "ALTER TABLE task_history ADD COLUMN events_json TEXT"
            )

        if "conversation_id" not in columns:
            connection.execute(
                "ALTER TABLE task_history ADD COLUMN conversation_id TEXT"
            )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_task_history_created_at
            ON task_history(created_at DESC)
            """
        )


def _save_history_record(
    record: TaskRecord,
    completed_at: str | None = None,
) -> None:
    result_json = (
        json.dumps(record.result, ensure_ascii=False)
        if record.result is not None
        else None
    )
    events_json = (
        json.dumps(record.events, ensure_ascii=False, default=str)
        if record.events
        else None
    )

    with _history_connection() as connection:
        connection.execute(
            """
            INSERT INTO task_history (
                task_id,
                task,
                status,
                created_at,
                completed_at,
                result_json,
                error,
                events_json,
                conversation_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                task = excluded.task,
                status = excluded.status,
                created_at = excluded.created_at,
                completed_at = excluded.completed_at,
                result_json = excluded.result_json,
                error = excluded.error,
                events_json = excluded.events_json,
                conversation_id = excluded.conversation_id
            """,
            (
                record.task_id,
                record.task,
                record.status,
                record.created_at,
                completed_at,
                result_json,
                record.error,
                events_json,
                record.conversation_id,
            ),
        )


def _load_history(limit: int = 100) -> list[dict[str, Any]]:
    safe_limit = max(1, min(limit, 500))

    with _history_connection() as connection:
        connection.row_factory = sqlite3.Row

        rows = connection.execute(
            """
            SELECT
                task_id,
                task,
                status,
                created_at,
                completed_at,
                result_json,
                error,
                events_json,
                conversation_id
            FROM task_history
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()

    history: list[dict[str, Any]] = []

    for row in rows:
        result = None
        events: list[dict[str, Any]] = []

        if row["result_json"]:
            try:
                result = json.loads(row["result_json"])
            except (TypeError, ValueError):
                result = None

        if row["events_json"]:
            try:
                loaded_events = json.loads(row["events_json"])
                if isinstance(loaded_events, list):
                    events = loaded_events
            except (TypeError, ValueError):
                events = []

        history.append(
            {
                "task_id": row["task_id"],
                "task": row["task"],
                "status": row["status"],
                "created_at": row["created_at"],
                "completed_at": row["completed_at"],
                "result": result,
                "error": row["error"],
                "conversation_id": (
                    row["conversation_id"]
                    if "conversation_id" in row.keys()
                    else None
                ),
            }
        )

    return history


_init_history_db()


class StartTaskRequest(BaseModel):
    task: str
    conversation_id: str | None = None


def _emit_to_session(task_id: str, event: dict[str, Any]) -> None:
    """Push a runtime event into the task's queue without blocking the worker."""
    with _tasks_lock:
        session = _sessions.get(task_id)

        if session is None or session.closed:
            return

        queue = session.events

    try:
        queue.put_nowait(event)

    except Full:
        # A connected UI should normally consume events immediately. If the
        # queue ever fills, drop the oldest event and keep the newest event so
        # the worker thread can never be blocked by telemetry.
        try:
            queue.get_nowait()
        except Empty:
            pass

        try:
            queue.put_nowait(event)
        except Full:
            pass


def _run_task(task_id: str, task_text: str) -> None:
    with _tasks_lock:
        record = _tasks.get(task_id)

        if record is None:
            return

        record.status = "running"
        _save_history_record(record)

        session = _sessions.get(task_id)

    if session is None:
        return

    runtime = CodingAgentRuntimeV3(
        approval_resolver=WebApprovalResolver(task_id),
    )

    def handle_runtime_event(event: dict[str, Any]) -> None:
        with _tasks_lock:
            current_record = _tasks.get(task_id)
            if current_record is not None:
                current_record.events.append(event)
        _emit_to_session(task_id, event)

    try:
        report = runtime.run(
            task_text,
            on_event=handle_runtime_event,
            cancel_requested=session.cancel_event.is_set,
            conversation_id=record.conversation_id,
        )

        with _tasks_lock:
            record = _tasks.get(task_id)

            if record is not None:
                record.status = report.status.value
                record.result = serialize_state(report.state)
                _save_history_record(
                    record,
                    completed_at=datetime.now(timezone.utc).isoformat(),
                )

        if report.status.value == "blocked":
            _emit_to_session(
                task_id,
                {
                    "type": "task_blocked",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "status": "blocked",
                    "summary": report.answer,
                    "success": False,
                },
            )

    except Exception as error:
        # runtime.run() already turns almost everything into a RuntimeReport;
        # this only guards against something raising past that boundary.
        with _tasks_lock:
            record = _tasks.get(task_id)

            if record is not None:
                record.status = "failed"
                record.error = str(error)
                _save_history_record(
                    record,
                    completed_at=datetime.now(timezone.utc).isoformat(),
                )

        _emit_to_session(
            task_id,
            {
                "type": "task_failed",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "step_id": 0,
                "status": "failed",
                "summary": str(error),
                "success": False,
            },
        )

    finally:
        # The terminal event is already in the queue (when one was emitted),
        # so an attached WebSocket can finish sending it using its local queue
        # reference. Removing the registry entry here prevents abandoned task
        # sessions from accumulating after the worker exits.
        _close_session(task_id)


def _close_session(task_id: str) -> None:
    with _tasks_lock:
        session = _sessions.get(task_id)

        if session is None:
            return

        for pending in session.pending_approvals.values():
            pending.approved = False
            pending.resolved.set()

        session.pending_approvals.clear()
        session.closed = True
        _sessions.pop(task_id, None)


def _resolve_approval(
    task_id: str,
    approval_id: str,
    approved: bool,
) -> bool:
    """Resolve one pending approval only for its owning task session."""
    with _tasks_lock:
        session = _sessions.get(task_id)

        if session is None or session.closed:
            return False

        pending = session.pending_approvals.get(approval_id)

        if pending is None or pending.resolved.is_set():
            return False

        pending.approved = approved
        pending.decision = "approved" if approved else "rejected"
        pending.resolved.set()

        return True


def _reject_pending_approvals(session: TaskSession) -> None:
    """Release a disconnected worker safely as rejected, never approved."""
    with _tasks_lock:
        for pending in session.pending_approvals.values():
            if not pending.resolved.is_set():
                pending.approved = False
                pending.decision = "disconnected"
                pending.resolved.set()


@app.post("/tasks")
def start_task(payload: StartTaskRequest) -> dict[str, str]:
    task_text = payload.task.strip()

    if not task_text:
        raise HTTPException(
            status_code=400,
            detail="Task cannot be empty.",
        )

    task_id = uuid.uuid4().hex
    conversation_id = payload.conversation_id

    with _tasks_lock:
        record = TaskRecord(
            task_id=task_id,
            task=task_text,
            conversation_id=conversation_id,
        )
        _tasks[task_id] = record
        _sessions[task_id] = TaskSession(
            task_id=task_id,
        )

        _save_history_record(record)

    response = {"task_id": task_id}
    if conversation_id:
        response["conversation_id"] = conversation_id
    return response


@app.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str) -> dict[str, str]:
    """Request cooperative cancellation for a running or queued task."""
    with _tasks_lock:
        record = _tasks.get(task_id)
        if record is None:
            history = _load_history_detail(task_id)
            if history is not None and history["status"] in {
                "completed",
                "failed",
                "blocked",
                "cancelled",
            }:
                return {
                    "task_id": task_id,
                    "status": history["status"],
                }
            raise HTTPException(
                status_code=404,
                detail="Unknown task_id.",
            )

        if record.status in {
            "completed",
            "failed",
            "blocked",
            "cancelled",
        }:
            return {
                "task_id": task_id,
                "status": record.status,
            }

        session = _sessions.get(task_id)
        if session is None:
            raise HTTPException(
                status_code=404,
                detail="Unknown task_id.",
            )

        session.cancel_event.set()

        # Release any GUI approval immediately. Runtime V3 will observe the
        # cancellation request and return CANCELLED instead of staying blocked.
        for pending in session.pending_approvals.values():
            if not pending.resolved.is_set():
                pending.approved = False
                pending.decision = "cancelled"
                pending.resolved.set()

        record.status = "cancelling"
        _save_history_record(record)

    _emit_to_session(
        task_id,
        {
            "type": "task_cancelling",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "status": "cancelling",
            "summary": (
                "Cancellation requested. "
                "Stopping at the next safe point."
            ),
            "success": False,
        },
    )

    return {
        "task_id": task_id,
        "status": "cancelling",
    }


@app.websocket("/ws/task/{task_id}")
async def task_websocket(
    websocket: WebSocket,
    task_id: str,
) -> None:
    with _tasks_lock:
        session = _sessions.get(task_id)
        record = _tasks.get(task_id)

    if session is None or record is None:
        await websocket.close(code=1008)
        return

    await websocket.accept()

    start_worker = False
    reject_connection = False

    with _tasks_lock:
        # A queue has one consumer. Reject another simultaneous subscriber so
        # it cannot steal events from the task's active UI connection.
        if session.closed or session.connected:
            reject_connection = True
        else:
            session.connected = True

            if not session.worker_started:
                session.worker_started = True
                start_worker = True

    if reject_connection:
        await websocket.close(code=1008)
        return

    if start_worker:
        _executor.submit(
            _run_task,
            task_id,
            record.task,
        )

    try:
        while True:
            try:
                event = session.events.get_nowait()

            except Empty:
                try:
                    message = await asyncio.wait_for(
                        websocket.receive_json(),
                        timeout=0.1,
                    )

                except asyncio.TimeoutError:
                    continue

                if (
                    isinstance(message, dict)
                    and message.get("type") == "approval_response"
                    and isinstance(message.get("approval_id"), str)
                    and isinstance(message.get("approved"), bool)
                ):
                    _resolve_approval(
                        task_id,
                        message["approval_id"],
                        message["approved"],
                    )

                continue

            await websocket.send_json(event)

            if event.get("type") in {
                "task_completed",
                "task_failed",
                "task_blocked",
                "task_cancelled",
            }:
                break

    except WebSocketDisconnect:
        return

    finally:
        # Do not close a running session on disconnect: the worker must keep
        # its task-local event queue so a reconnect can receive later events.
        # _run_task closes the session after the worker reaches a terminal
        # state, preventing completed sessions from becoming zombies.
        with _tasks_lock:
            active_session = _sessions.get(task_id)

            if active_session is session:
                active_session.connected = False

        _reject_pending_approvals(session)


@app.get("/history")
def get_history(limit: int = 100) -> list[dict[str, Any]]:
    return _load_history(limit)


def _load_history_detail(task_id: str) -> dict[str, Any] | None:
    with _history_connection() as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT
                task_id,
                task,
                status,
                created_at,
                completed_at,
                result_json,
                error,
                events_json,
                conversation_id
            FROM task_history
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()

    if row is None:
        return None

    result = None
    events: list[dict[str, Any]] = []

    if row["result_json"]:
        try:
            result = json.loads(row["result_json"])
        except (TypeError, ValueError):
            result = None

    if row["events_json"]:
        try:
            loaded_events = json.loads(row["events_json"])
            if isinstance(loaded_events, list):
                events = loaded_events
        except (TypeError, ValueError):
            events = []

    return {
        "task_id": row["task_id"],
        "task": row["task"],
        "status": row["status"],
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
        "result": result,
        "error": row["error"],
        "events": events,
        "conversation_id": (
            row["conversation_id"]
            if "conversation_id" in row.keys()
            else None
        ),
    }


@app.get("/history/{task_id}")
def get_history_detail(task_id: str) -> dict[str, Any]:
    detail = _load_history_detail(task_id)

    if detail is None:
        raise HTTPException(
            status_code=404,
            detail="History entry not found.",
        )

    return detail


@app.get("/tasks/{task_id}")
def get_task(task_id: str) -> dict[str, Any]:
    with _tasks_lock:
        record = _tasks.get(task_id)

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Unknown task_id.",
        )

    return {
        "task_id": record.task_id,
        "task": record.task,
        "status": record.status,
        "created_at": record.created_at,
        "result": record.result,
        "error": record.error,
        "conversation_id": record.conversation_id,
    }


@app.get("/project")
def get_project() -> dict[str, Any]:
    runtime = CodingAgentRuntimeV3()
    profile = runtime.discovery.discover()

    return {
        "root": str(getattr(profile, "root", "")),
        "test_frameworks": sorted(
            getattr(profile, "test_frameworks", set())
        ),
    }


class RenameConversationRequest(BaseModel):
    title: str


@app.get("/conversations")
def list_conversations(limit: int = 50) -> list[dict[str, Any]]:
    return default_conversation_store.list_conversations(limit=limit)


@app.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str) -> dict[str, Any]:
    if not default_conversation_store.has(conversation_id):
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        )
    conv = default_conversation_store.get(conversation_id)
    return {
        "conversation_id": conv.conversation_id,
        "title": conv.title or "New Conversation",
        "created_at": conv.created_at,
        "updated_at": conv.updated_at,
        "messages": [
            {"role": m.get("role", "user"), "content": m.get("content", "")}
            for m in conv.messages
            if m.get("role") in {"user", "assistant"}
        ],
    }


@app.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    payload: RenameConversationRequest,
) -> dict[str, Any]:
    if not default_conversation_store.has(conversation_id):
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        )
    success = default_conversation_store.rename_conversation(
        conversation_id,
        payload.title,
    )
    if not success:
        raise HTTPException(
            status_code=400,
            detail="Title cannot be empty.",
        )
    return {
        "conversation_id": conversation_id,
        "title": payload.title.strip(),
        "success": True,
    }


@app.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: str) -> dict[str, Any]:
    if not default_conversation_store.has(conversation_id):
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        )
    default_conversation_store.delete_conversation(conversation_id)
    return {
        "conversation_id": conversation_id,
        "deleted": True,
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "version": BACKEND_VERSION,
        "build_timestamp": BUILD_TIMESTAMP,
    }


@app.get("/version")
@app.get("/api/version")
def version() -> dict[str, str]:
    return {
        "version": BACKEND_VERSION,
        "build_timestamp": BUILD_TIMESTAMP,
    }

