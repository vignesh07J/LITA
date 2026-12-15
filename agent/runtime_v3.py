"""Runtime V3: deterministic orchestration around a replaceable LLM provider."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from time import perf_counter
from datetime import datetime, timezone
from typing import Any, Callable
import ast

from agent.actions import ActionKind, AgentAction
from agent.context import ContextBuilder
from agent.capability_router import CapabilityRouter
from agent.capabilities import Capability
from agent.contracts import ToolResult
from agent.progress import ProgressKind, ProgressTracker
from agent.recovery import RecoveryManager
from agent.repetition import RepetitionGuard
from agent.registry import ToolRegistry, build_default_registry
from agent.requirements import ReqKind, RequirementSet
import json
import re
import subprocess

from agent.requirement_parser import RequirementParser
from agent.task_state_v3 import TaskState, TaskStatus, TaskStep
from core.conversation import ConversationStore, default_conversation_store
from core.normalizer import normalize_code_newlines
from llm.contracts import LLMProvider
from llm.ollama_provider import OllamaProvider
from project.discovery import ProjectDiscovery, ProjectProfile
from security.audit import AuditLogger
from security.approval import (
    ApprovalRequest,
    ApprovalResolver,
    clear_pre_approvals,
    get_last_approval_id,
    record_pre_approval,
    request_approval,
    reset_approval_resolver,
    reset_audit_logger,
    set_approval_resolver,
    set_audit_logger,
    set_last_approval_id,
)
from security.permissions import WORKSPACE, safe_path
from validation.engine import ValidationEngine
from validation.models import ValidationReport


@dataclass
class RuntimeReport:
    status: TaskStatus
    answer: str
    state: TaskState


class CodingAgentRuntimeV3:
    TOTAL_STEP_LIMIT = 24
    RECOVERY_LIMIT = 6
    REPEAT_LIMIT = 2
    TEST_FILE_PREFIXES = ("test_",)
    TEST_FILE_SUFFIXES = ("_test.py",)

    def __init__(
        self,
        provider: LLMProvider | None = None,
        registry: ToolRegistry | None = None,
        discovery: ProjectDiscovery | None = None,
        validator: ValidationEngine | None = None,
        audit: AuditLogger | None = None,
        approval_resolver: ApprovalResolver | None = None,
        conversation_store: ConversationStore | None = None,
    ) -> None:
        self.provider = provider or OllamaProvider()
        self.registry = registry or build_default_registry()
        self.discovery = discovery or ProjectDiscovery()
        self.validator = validator or ValidationEngine(self.discovery)
        self.audit = audit or AuditLogger()
        self.progress = ProgressTracker()
        self.repetition = RepetitionGuard(self.REPEAT_LIMIT)
        self.recovery = RecoveryManager(self.RECOVERY_LIMIT)
        self.requirement_parser = RequirementParser()
        self.capability_router = CapabilityRouter()
        self.current_capability = Capability.ANSWER
        self.task_capability = Capability.ANSWER
        self.approval_resolver = approval_resolver
        self.conversation_store = (
            conversation_store
            if conversation_store is not None
            else default_conversation_store
        )
        self._current_conversation = None
        self._event_sink: Callable[[dict[str, Any]], None] | None = None
        self._cancel_requested: Callable[[], bool] = lambda: False
        self._last_validation_failures: list[tuple[str, str, str]] | None = None
        self._workspace_mutations_at_last_validation: int = -1

    def _emit_event(self, event_type: str, **data: Any) -> None:
        if self._event_sink is None:
            return

        event = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **data,
        }

        try:
            self._event_sink(event)
        except Exception:
            # Telemetry must never break the agent execution path.
            return

    def run(
        self,
        task: str,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        cancel_requested: Callable[[], bool] | None = None,
        conversation_id: str | None = None,
    ) -> RuntimeReport:
        self._cancel_requested = cancel_requested or (lambda: False)
        token = set_approval_resolver(self.approval_resolver)
        token_audit = set_audit_logger(self.audit)
        clear_pre_approvals()
        try:
            return self._run(task, on_event, conversation_id=conversation_id)
        finally:
            clear_pre_approvals()
            reset_audit_logger(token_audit)
            reset_approval_resolver(token)

    def _run(
        self,
        task: str,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        conversation_id: str | None = None,
    ) -> RuntimeReport:
        self.repetition = RepetitionGuard(self.REPEAT_LIMIT)
        self.recovery.reset()
        self._event_sink = on_event
        self._last_validation_failures = None
        self._workspace_mutations_at_last_validation = -1
        self._last_proposed_action = None
        self._identical_action_count = 0
        self._initial_file_snapshots: dict[str, str] = {}
        state = TaskState(task.strip())

        self._emit_event(
            "task_started",
            step_id=0,
            status=state.status.value,
            summary=state.task or "Task execution started.",
        )

        cancelled = self._cancel_if_requested(state)
        if cancelled:
            return cancelled

        if not state.task:
            state.fail("Task cannot be empty.")
            return RuntimeReport(
                state.status,
                state.failure_reason or "",
                state,
            )

        conversation = (
            self.conversation_store.get(conversation_id)
            if conversation_id
            else None
        )
        self._current_conversation = conversation
        history_messages = (
            conversation.to_history_list()
            if conversation is not None
            else []
        )
        if conversation is not None:
            conversation.add_user_message(state.task)

        cancelled = self._cancel_if_requested(state)
        if cancelled:
            if conversation is not None:
                conversation.rollback_last_user_message()
            self._current_conversation = None
            return cancelled

        decision = self.capability_router.classify(state.task)
        state.requirements = (
            RequirementSet()
            if decision.capability is Capability.MEMORY
            else self.requirement_parser.parse(state.task)
        )

        # Snapshot initial state of files mentioned in requirements
        for req in state.requirements.requirements:
            fname = None
            if req.description.endswith(" is modified"):
                fname = req.description[:-len(" is modified")]
            elif req.description.endswith(" exists"):
                fname = req.description[:-len(" exists")]
            if fname:
                try:
                    p = safe_path(fname)
                    if p and p.exists() and p.is_file():
                        self._initial_file_snapshots[fname] = p.read_text(encoding="utf-8", errors="replace")
                except Exception:
                    pass

        self.current_capability = decision.capability
        self.task_capability = decision.capability
        self.audit.record_step(
            event_type="capability_selected",
            step_id=0,
            tool=None,
            arguments=None,
            status=TaskStatus.PLANNING.value,
            result=f"{decision.capability.value}: {decision.reason}",
            approval_status="not_required",
            synthetic=True,
        )
        self._emit_event(
            "capability_selected",
            step_id=0,
            status=TaskStatus.PLANNING.value,
            summary=f"{decision.capability.value}: {decision.reason}",
        )

        if decision.capability in {Capability.ANSWER, Capability.MEMORY}:
            profile = ProjectProfile(
                root=getattr(self.discovery, "root", WORKSPACE)
            )
        else:
            profile = self.discovery.discover()

        self._add_inspection_requirements(state, profile)

        cancelled = self._cancel_if_requested(state)
        if cancelled:
            if conversation is not None:
                conversation.rollback_last_user_message()
            self._current_conversation = None
            return cancelled

        if (
            decision.capability is Capability.ANSWER
            and hasattr(self.provider, "generate_conversation")
            and callable(getattr(self.provider, "generate_conversation"))
        ):
            state.status = TaskStatus.PLANNING
            try:
                try:
                    answer_text = self.provider.generate_conversation(
                        task=state.task,
                        conversation_history=history_messages,
                    )
                except TypeError:
                    answer_text = self.provider.generate_conversation(
                        ContextBuilder().build(
                            state,
                            profile.planner_context(),
                            self.registry.planner_catalog(
                                self.capability_router.allowed_tools(
                                    self.current_capability,
                                    state.validation_required,
                                )
                            ),
                            conversation_history=history_messages,
                        )
                    )

                cancelled = self._cancel_if_requested(state)
                if cancelled:
                    if conversation is not None:
                        conversation.rollback_last_user_message()
                    self._current_conversation = None
                    return cancelled

                if isinstance(answer_text, AgentAction):
                    action = answer_text
                else:
                    action = AgentAction(
                        ActionKind.RESPOND,
                        reason="Conversational response generated.",
                        answer=str(answer_text).strip(),
                        evidence_step_ids=(),
                    )
                return self._accept_final(state, action, TaskStatus.COMPLETED)
            except Exception as error:
                if conversation is not None:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                state.fail(f"Conversational generation failed: {error}")
                self.audit.record_step(
                    event_type="task_failed",
                    step_id=len(state.steps) + 1,
                    tool=None,
                    arguments=None,
                    status=state.status.value,
                    result=state.failure_reason or "",
                    approval_status="not_required",
                    synthetic=True,
                )
                self._emit_event(
                    "task_failed",
                    step_id=len(state.steps) + 1,
                    status=state.status.value,
                    summary=state.failure_reason or "",
                    success=False,
                )
                return RuntimeReport(
                    state.status,
                    state.failure_reason or "",
                    state,
                )

        if decision.capability is not Capability.ANSWER:
            # Refresh known file requirements immediately so the planner
            # starts with an accurate view of which requested files already exist.
            self._refresh_file_requirements(state)


            self.audit.record_step(
                event_type="task_started",
                step_id=0,
                tool=None,
                arguments=None,
                status=TaskStatus.PLANNING.value,
                result=profile.summary(),
                approval_status="not_required",
                synthetic=True,
            )

            self._emit_event(
                "project_detected",
                step_id=0,
                status=state.status.value,
                summary=profile.summary(),
            )

        if self._is_safe_file_inventory_task(state):
            report = self._complete_inventory(state, profile)
            if conversation is not None and report.status is not TaskStatus.COMPLETED:
                conversation.rollback_last_user_message()
            self._current_conversation = None
            return report

        for _ in range(self.TOTAL_STEP_LIMIT):
            cancelled = self._cancel_if_requested(state)
            if cancelled:
                if conversation is not None:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                return cancelled

            obligation_report = self._run_pending_validation_obligation(state, profile)
            if obligation_report is not None:
                if conversation is not None:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                return obligation_report

            state.status = TaskStatus.PLANNING

            try:
                action = self.provider.decide_next_action(
                    ContextBuilder().build(
                        state,
                        profile.planner_context(),
                        self.registry.planner_catalog(
                            self.capability_router.allowed_tools(
                                self.current_capability,
                                state.validation_required,
                            )
                        ),
                        conversation_history=history_messages,
                    )
                )
            except Exception as error:
                if conversation is not None:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                return self._fail(
                    state,
                    f"Planning failed: {error}",
                )

            cancelled = self._cancel_if_requested(state)
            if cancelled:
                if conversation is not None:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                return cancelled

            self.audit.record_step(
                event_type="action_proposed",
                step_id=len(state.steps) + 1,
                tool=action.tool,
                arguments=action.to_dict(),
                status=TaskStatus.PLANNING.value,
                result=action.reason,
                approval_status="pending",
                synthetic=True,
            )

            self._emit_event(
                "action_proposed",
                step_id=len(state.steps) + 1,
                tool=action.tool,
                arguments=action.arguments,
                status=state.status.value,
                summary=action.reason,
            )

            action_signature = (
                action.kind.value,
                action.tool,
                json.dumps(action.arguments or {}, sort_keys=True, default=str),
                action.answer or "",
            )
            if action_signature == self._last_proposed_action:
                self._identical_action_count += 1
            else:
                self._last_proposed_action = action_signature
                self._identical_action_count = 1

            if (
                self._identical_action_count >= 3
                and (
                    action.kind is not ActionKind.TOOL
                    or (
                        state.steps
                        and state.steps[-1].result.error_code == "duplicate_action_blocked"
                    )
                )
            ):
                message = (
                    f"Repeated identical action proposed {self._identical_action_count} times without progress: "
                    f"{action.reason or action.tool or action.kind.value}. "
                    "The existing successful result must be reused; halting instead of retrying."
                )
                state.status = TaskStatus.FAILED
                self.audit.record_step(
                    event_type="recovery_aborted",
                    step_id=len(state.steps) + 1,
                    tool=action.tool,
                    arguments=action.arguments,
                    status=TaskStatus.FAILED.value,
                    result=message,
                    approval_status="not_required",
                    synthetic=True,
                )
                self._emit_event(
                    "task_failed",
                    step_id=len(state.steps) + 1,
                    status=TaskStatus.FAILED.value,
                    summary=message,
                )
                if conversation is not None:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                return self._fail(state, message)

            if action.kind is ActionKind.TOOL:
                report = self._run_tool_action(
                    state,
                    action,
                )
                if report:
                    if conversation is not None and report.status is not TaskStatus.COMPLETED:
                        conversation.rollback_last_user_message()
                    self._current_conversation = None
                    return report

                # A successful planner-issued test command is a trigger for
                # the deterministic validation engine. The terminal result
                # itself is not treated as sufficient validation evidence.
                if (
                    action.tool == "run_terminal"
                    and not state.validated
                    and self._is_test_command(
                        str((action.arguments or {}).get("command", "")),
                        profile,
                    )
                ):
                    validation_report = self._validate(
                        state,
                        profile,
                    )

                    cancelled = self._cancel_if_requested(state)
                    if cancelled:
                        if conversation is not None:
                            conversation.rollback_last_user_message()
                        self._current_conversation = None
                        return cancelled

                    if validation_report.passed:
                        state.mark_validated()
                        self._sync_outcome_requirements(
                            state,
                        )

                continue

            report = self._run_final_action(
                state,
                profile,
                action,
            )

            if report:
                if conversation is not None and report.status is not TaskStatus.COMPLETED:
                    conversation.rollback_last_user_message()
                self._current_conversation = None
                return report

        if conversation is not None:
            conversation.rollback_last_user_message()
        self._current_conversation = None
        return self._fail(
            state,
            f"Total step limit ({self.TOTAL_STEP_LIMIT}) reached without verified completion.",
        )

    def _complete_inventory(
        self,
        state: TaskState,
        profile: ProjectProfile,
    ) -> RuntimeReport:
        if self.current_capability in {Capability.MODIFY, Capability.SOLVE, Capability.EXECUTE}:
            return self._fail(state, "Inventory completion shortcut invoked on a non-read-only task.")

        if any(r.description.endswith(" is modified") for r in state.requirements.requirements):
            return self._fail(state, "Inventory completion shortcut invoked with pending file modification requirements.")

        action = AgentAction(
            ActionKind.TOOL,
            "Deterministically inspect workspace root for a file inventory.",
            tool="list_files",
            arguments={"path": "."},
        )

        report = self._run_tool_action(
            state,
            action,
        )

        if report:
            return report

        evidence_id = state.steps[-1].id
        listing = state.steps[-1].result.summary

        answer = (
            "I found these workspace entries:\n\n"
            + listing
            + "\n\nProject detection: "
            + profile.summary()
        )

        response = AgentAction(
            ActionKind.RESPOND,
            "A successful workspace listing satisfies this read-only request.",
            answer=answer,
            evidence_step_ids=(evidence_id,),
        )

        return self._accept_final(
            state,
            response,
            TaskStatus.COMPLETED,
        )

    # ---------- Hard runtime-level action filter ----------

    def _last_successful_duplicate(
        self,
        state: TaskState,
        action: AgentAction,
    ) -> TaskStep | None:
        for step in reversed(state.steps):
            if (
                step.action.tool == action.tool
                and step.action.arguments == action.arguments
                and step.succeeded
            ):
                return step

        return None

    def _path_mutated_since(
        self,
        state: TaskState,
        step_id: int,
        path: str,
    ) -> bool:
        for step in state.steps:
            if step.id <= step_id:
                continue

            changed = getattr(
                step.result,
                "changed_paths",
                None,
            ) or []

            if path in changed:
                return True

        return False

    def _create_target_already_exists(
        self,
        state: TaskState,
        path: str,
    ) -> bool:
        for step in state.steps:
            if (
                step.action.tool == "create_file"
                and step.action.arguments
                and step.action.arguments.get("path") == path
                and step.succeeded
                and step.result.data.get("no_op")
            ):
                return True

        return False

    def _apply_hard_action_filter(
        self,
        state: TaskState,
        action: AgentAction,
    ) -> str | None:
        """Return a rejection message if this action must be blocked before execution, else None."""

        args = action.arguments or {}

        if action.tool == "create_file":
            path = args.get("path")

            if path and self._create_target_already_exists(
                state,
                path,
            ):
                return (
                    f"Duplicate create_file blocked: '{path}' is already known "
                    "to exist from an earlier create_file result. "
                    "Use edit_file to modify it instead of create_file."
                )

        duplicate = self._last_successful_duplicate(
            state,
            action,
        )

        if duplicate is not None:
            path = args.get("path")

            if path is None or not self._path_mutated_since(
                state,
                duplicate.id,
                path,
            ):
                if action.tool == "edit_file" and path:
                    has_unmet = any(
                        r.description.startswith(path) and not r.satisfied
                        for r in state.requirements.requirements
                    )
                    if has_unmet:
                        return (
                            f"Duplicate action blocked: edit_file on '{path}' with these exact arguments "
                            f"already succeeded at step {duplicate.id}, but requested changes remain incomplete. "
                            "Do not repeat the identical arguments. Inspect the saved content in 'inspected_files' "
                            "and propose a different edit_file with the missing implementation."
                        )
                    else:
                        return (
                            f"Duplicate action blocked: edit_file on '{path}' with these exact arguments "
                            f"already succeeded at step {duplicate.id} and is verified on disk. "
                            "Do not edit this file again. Proceed to run tests with run_terminal or complete the task."
                        )
                return (
                    f"Duplicate action blocked: {action.tool} with these exact "
                    f"arguments already succeeded at step {duplicate.id} and "
                    "nothing relevant has changed since. Choose a different "
                    "tool, different arguments, or propose respond/complete."
                )

        return None

    @staticmethod
    def _workspace_mutated_since(
        state: TaskState,
        step_id: int,
    ) -> bool:
        """Return whether later successful work changed the workspace."""

        return any(
            step.id > step_id
            and step.succeeded
            and bool(step.result.changed_paths)
            for step in state.steps
        )

    def _unchanged_failed_terminal_action(
        self,
        state: TaskState,
        action: AgentAction,
    ) -> TaskStep | None:
        """Find an earlier failed identical terminal action still invalidated by the same state."""

        if action.tool != "run_terminal":
            return None

        for step in reversed(state.steps):
            if (
                step.action.tool == action.tool
                and step.action.arguments == action.arguments
                and not step.succeeded
            ):
                if not self._workspace_mutated_since(
                    state,
                    step.id,
                ):
                    return step
                return None

        return None

    def _reject_duplicate_action(
        self,
        state: TaskState,
        action: AgentAction,
        message: str,
    ) -> RuntimeReport | None:
        result = ToolResult(
            False,
            message,
            error_code="duplicate_action_blocked",
        )

        step = state.add_step(
            action,
            result,
            TaskStatus.REPEATED_ACTION,
            synthetic=True,
        )

        self.audit.record_step(
            event_type="duplicate_action_blocked",
            step_id=step.id,
            tool=action.tool,
            arguments=action.arguments,
            status=state.status.value,
            result=message,
            approval_status="not_executed",
            synthetic=True,
        )

        return None

    # -------------------------------------------------------

    def _run_tool_action(
        self,
        state: TaskState,
        action: AgentAction,
    ) -> RuntimeReport | None:
        assert action.tool is not None

        cancelled = self._cancel_if_requested(state)
        if cancelled:
            return cancelled

        allowed, next_capability, capability_reason = self.capability_router.authorize(
            self.current_capability,
            action.tool,
            state.validation_required,
        )
        if not allowed:
            return self._synthetic_failure(
                state, action, capability_reason,
                "capability_denied", TaskStatus.BLOCKED,
            )
        if next_capability is not self.current_capability:
            previous = self.current_capability
            self.current_capability = next_capability
            self.audit.record_step(
                event_type="capability_transition",
                step_id=len(state.steps) + 1, tool=action.tool,
                arguments=None, status=TaskStatus.PLANNING.value,
                result=f"{previous.value} -> {next_capability.value}: {capability_reason}",
                approval_status="not_required", synthetic=True,
            )

        registered = self.registry.get(
            action.tool,
        )

        if registered is None:
            return self._synthetic_failure(
                state,
                action,
                "Unknown registered tool.",
                "policy_denied",
                TaskStatus.BLOCKED,
            )

        rejection = self._apply_hard_action_filter(
            state,
            action,
        )

        if rejection is not None:
            return self._reject_duplicate_action(
                state,
                action,
                rejection,
            )

        failed_terminal = self._unchanged_failed_terminal_action(
            state,
            action,
        )

        if failed_terminal is not None:
            return self._synthetic_failure(
                state,
                action,
                (
                    "Terminal command was not retried because identical "
                    f"arguments already failed at step {failed_terminal.id} "
                    "and the workspace has not changed. Previous error: "
                    f"{failed_terminal.result.summary}"
                ),
                "unchanged_terminal_failure",
                TaskStatus.FAILED,
            )

        repeat = self.repetition.check(
            action,
        )

        if repeat.blocked:
            result = ToolResult(
                False,
                "Repeated action blocked; choose a different tool, arguments, or recovery strategy.",
                error_code="repetition_blocked",
            )

            step = state.add_step(
                action,
                result,
                TaskStatus.REPEATED_ACTION,
                synthetic=True,
            )

            self.audit.record_step(
                event_type="repetition_blocked",
                step_id=step.id,
                tool=action.tool,
                arguments=action.arguments,
                status=state.status.value,
                result=result.summary,
                approval_status="not_executed",
                synthetic=True,
            )

            return self._consume_recovery(
                state,
                "repeated action",
            )

        # Enforce approval gate before workspace-mutating actions
        if action.tool in {"create_file", "edit_file", "delete_file"}:
            path = action.arguments.get("path")
            if not isinstance(path, str):
                return self._synthetic_failure(
                    state,
                    action,
                    "Tool argument 'path' must be a string.",
                    "invalid_arguments",
                    TaskStatus.BLOCKED,
                )

            try:
                target_path = safe_path(path)
            except Exception as error:
                return self._synthetic_failure(
                    state,
                    action,
                    f"Path security violation: {error}",
                    "policy_denied",
                    TaskStatus.BLOCKED,
                )

            if action.tool == "create_file":
                if target_path.exists():
                    conflict_msg = (
                        f"File already exists: {path}. "
                        "To prevent accidental overwrites, the existing file was not modified. "
                        "Would you like to inspect the existing file or propose a separate new filename?"
                    )
                    return self._synthetic_failure(
                        state,
                        action,
                        conflict_msg,
                        "file_conflict",
                        TaskStatus.BLOCKED,
                    )
                else:
                    old_content = ""
                    new_content = normalize_code_newlines(str(action.arguments.get("content", "")), filename=path)
                    skip_approval = False
            elif action.tool == "edit_file":
                new_content = normalize_code_newlines(str(action.arguments.get("new_content", "")), filename=path)
                if target_path.exists() and target_path.is_file():
                    try:
                        old_content = target_path.read_text(encoding="utf-8")
                    except Exception:
                        old_content = ""
                else:
                    old_content = ""
                skip_approval = (old_content == new_content)
            elif action.tool == "delete_file":
                new_content = ""
                if target_path.exists() and target_path.is_file():
                    try:
                        old_content = target_path.read_text(encoding="utf-8")
                    except Exception:
                        old_content = ""
                else:
                    old_content = ""
                skip_approval = False
            else:
                skip_approval = True

            if not skip_approval:
                approval_req = ApprovalRequest(
                    title=path,
                    old_content=old_content,
                    new_content=new_content,
                )
                set_last_approval_id(approval_req.id)

                state.status = TaskStatus.BLOCKED

                self.audit.record_step(
                    event_type="approval_requested",
                    step_id=len(state.steps) + 1,
                    tool=action.tool,
                    arguments={"title": path, "kind": approval_req.kind},
                    status=TaskStatus.BLOCKED.value,
                    result=f"Approval requested before {action.tool}: {path}",
                    approval_status="requested",
                    approval_id=approval_req.id,
                    synthetic=True,
                )

                self._emit_event(
                    "approval_required",
                    step_id=len(state.steps) + 1,
                    status=TaskStatus.BLOCKED.value,
                    summary=f"Approval required before {action.tool}: {path}",
                    tool=action.tool,
                    path=path,
                    diff=approval_req.diff,
                    approval_id=approval_req.id,
                    request={
                        "id": approval_req.id,
                        "kind": approval_req.kind,
                        "title": approval_req.title,
                        "path": path,
                        "diff": approval_req.diff,
                        "content": new_content,
                    },
                )

                if self.approval_resolver is not None:
                    approved = self.approval_resolver(approval_req)
                    decision = approval_req.decision or ("approved" if approved else "rejected")
                else:
                    approved = request_approval(
                        path,
                        old_content,
                        new_content,
                    )
                    decision = approval_req.decision or ("approved" if approved else "rejected")

                self.audit.record_step(
                    event_type="approval_resolved",
                    step_id=len(state.steps) + 1,
                    tool=action.tool,
                    arguments={"title": path, "kind": approval_req.kind},
                    status="resolved",
                    result=f"Approval resolved: {decision}",
                    approval_status=decision,
                    approval_id=approval_req.id,
                    decision=decision,
                    synthetic=True,
                )

                cancelled = self._cancel_if_requested(state)
                if cancelled:
                    return cancelled

                if not approved:
                    result = ToolResult(
                        False,
                        f"The user rejected the file {action.tool.replace('_file', '')}. The file was not modified.",
                        error_code="user_rejected",
                    )
                    step = state.add_step(
                        action,
                        result,
                        TaskStatus.BLOCKED,
                        synthetic=True,
                    )
                    self.audit.record_step(
                        event_type="approval_rejected",
                        step_id=step.id,
                        tool=action.tool,
                        arguments=action.arguments,
                        status=TaskStatus.BLOCKED.value,
                        result=result.summary,
                        approval_status="rejected",
                        approval_id=approval_req.id,
                        decision=decision,
                        synthetic=True,
                    )
                    self._emit_event(
                        "approval_rejected",
                        step_id=step.id,
                        tool=action.tool,
                        status=TaskStatus.BLOCKED.value,
                        summary=result.summary,
                        error_code="user_rejected",
                    )
                    return RuntimeReport(
                        TaskStatus.BLOCKED,
                        f"Blocked: approval was rejected for {action.tool}. {result.summary}",
                        state,
                    )

                # Revalidate safe_path on approval
                try:
                    safe_path(path)
                except Exception as error:
                    return self._synthetic_failure(
                        state,
                        action,
                        f"Path security violation on approved action: {error}",
                        "policy_denied",
                        TaskStatus.BLOCKED,
                    )

                # Re-verify workspace state before approving mutation
                if action.tool == "create_file" and target_path.exists():
                    return self._synthetic_failure(
                        state,
                        action,
                        f"File conflict detected: {path} was created while approval was pending.",
                        "file_conflict",
                        TaskStatus.BLOCKED,
                    )
                elif action.tool in {"edit_file", "delete_file"}:
                    if not target_path.exists():
                        return self._synthetic_failure(
                            state,
                            action,
                            f"File conflict detected: {path} was removed while approval was pending.",
                            "file_conflict",
                            TaskStatus.BLOCKED,
                        )
                    try:
                        curr = target_path.read_text(encoding="utf-8")
                        if curr != old_content:
                            return self._synthetic_failure(
                                state,
                                action,
                                f"File conflict detected: {path} was modified while approval was pending.",
                                "file_conflict",
                                TaskStatus.BLOCKED,
                            )
                    except UnicodeDecodeError:
                        pass

                record_pre_approval(path, old_content, new_content)
                state.requirements.satisfy("approval granted before mutation")

        state.status = TaskStatus.EXECUTING

        started = perf_counter()

        result = self.registry.execute(
            action.tool,
            action.arguments,
        )

        duration_ms = int(
            (perf_counter() - started) * 1000
        )

        assessment = self.progress.assess(
            result,
        )

        status = {
            ProgressKind.PROGRESS: TaskStatus.PROGRESS,
            ProgressKind.NO_PROGRESS: TaskStatus.NO_PROGRESS,
            ProgressKind.BLOCKED: TaskStatus.BLOCKED,
            ProgressKind.FAILED: TaskStatus.FAILED,
        }[assessment.kind]

        step = state.add_step(
            action,
            result,
            status,
            duration_ms,
        )
        self._update_inspection_requirements(state, step)

        approval = (
            registered.definition.approval.value
            if registered.approval_required
            else "not_required"
        )
        last_appr_id = get_last_approval_id() if registered.approval_required else None
        decision_val = "approved" if (registered.approval_required and result.success) else None

        self.audit.record_step(
            event_type="tool_executed",
            step_id=step.id,
            tool=action.tool,
            arguments=action.arguments,
            status=status.value,
            result=result.summary,
            approval_status=approval,
            approval_id=last_appr_id,
            decision=decision_val,
            duration_ms=duration_ms,
        )

        self._emit_event(
            "tool_executed",
            step_id=step.id,
            tool=action.tool,
            status=status.value,
            summary=result.summary,
            duration_ms=duration_ms,
            success=result.success,
            error_code=result.error_code,
        )

        if result.success and action.tool == "list_files":
            existing_targets = self._existing_creation_targets_from_listing(
                state,
                action,
                result.summary,
            )
            if existing_targets:
                message = (
                    "Stopped before file creation because the workspace listing shows "
                    "these requested target files already exist: "
                    + ", ".join(f"'{path}'" for path in existing_targets)
                    + ". No files were created."
                )
                state.status = TaskStatus.BLOCKED
                state.failure_reason = message
                self.audit.record_step(
                    event_type="task_blocked",
                    step_id=step.id,
                    tool=action.tool,
                    arguments=action.arguments,
                    status=state.status.value,
                    result=message,
                    approval_status="not_required",
                    synthetic=True,
                )
                self._emit_event(
                    "task_blocked",
                    step_id=step.id,
                    tool=action.tool,
                    status=state.status.value,
                    summary=message,
                    success=False,
                )
                return RuntimeReport(state.status, message, state)

        if result.success and registered.definition.mutates_workspace and not result.data.get("no_op"):
            state.mark_changed(
                result.changed_paths,
            )

        # Ensure tool execution is audited above even if cancellation arrived immediately after execution
        cancelled = self._cancel_if_requested(state)
        if cancelled:
            return cancelled

        if result.success:
            if registered.definition.mutates_workspace:
                self._sync_outcome_requirements(state)
                self._refresh_file_requirements(state)

            # A successful no-op means the requested state is already present.
            # Refresh the requirements so the planner sees that fact immediately.
            if result.data.get("no_op"):
                self._refresh_file_requirements(state)
                return None

            if assessment.kind is ProgressKind.NO_PROGRESS:
                return self._consume_recovery(
                    state,
                    "no-progress action",
                )

            return None

        if result.error_code == "user_rejected":
            state.status = TaskStatus.BLOCKED

            return RuntimeReport(
                state.status,
                (
                    f"Blocked: approval was rejected for "
                    f"{action.tool}. {result.summary}"
                ),
                state,
            )

        if result.error_code == "policy_denied":
            state.status = TaskStatus.BLOCKED

            return RuntimeReport(
                state.status,
                (
                    f"Blocked: {action.tool} was rejected by "
                    f"security policy. {result.summary}"
                ),
                state,
            )

        return self._consume_recovery(
            state,
            result.summary,
        )

    def _is_test_command(
        self,
        command: str,
        profile: ProjectProfile,
    ) -> bool:
        """Return True when a terminal command matches a known project test command."""

        actual = " ".join(command.strip().casefold().split())

        if not actual:
            return False

        for test_command in profile.test_commands:
            expected = " ".join(
                str(part).strip().casefold()
                for part in test_command
            )

            if not expected:
                continue

            if actual == expected or actual.startswith(expected + " "):
                return True

        return False

    def _run_final_action(
        self,
        state: TaskState,
        profile: ProjectProfile,
        action: AgentAction,
    ) -> RuntimeReport | None:
        cancelled = self._cancel_if_requested(state)
        if cancelled:
            return cancelled

        self._refresh_file_requirements(
            state,
        )
        self._sync_outcome_requirements(
            state,
        )

        if self._can_respond_without_evidence(
            state,
            action,
        ):
            return self._accept_final(
                state,
                action,
                TaskStatus.COMPLETED,
            )

        had_empty_retrieval = any(
            self._is_empty_retrieval_step(step) for step in state.steps
        )
        has_listed = any(step.action.tool == "list_files" for step in state.steps)

        if (
            self.current_capability is Capability.INSPECT
            and action.kind is ActionKind.RESPOND
            and had_empty_retrieval
            and not has_listed
            and not self._has_substantive_inspection_evidence(state)
            and self.registry.get("list_files") is not None
        ):
            fallback_action = AgentAction(
                ActionKind.TOOL,
                "Fallback to list_files after code retrieval returned no indexed code.",
                tool="list_files",
                arguments={"path": "."},
            )
            report = self._run_tool_action(state, fallback_action)
            if report:
                return report
            return None

        by_id = {step.id: step for step in state.steps}
        if (
            self.current_capability is Capability.INSPECT
            and action.kind is ActionKind.RESPOND
            and action.evidence_step_ids
            and all(
                step_id in by_id and self._is_empty_retrieval_step(by_id[step_id])
                for step_id in action.evidence_step_ids
            )
        ):
            if not has_listed and self.registry.get("list_files") is not None:
                fallback_action = AgentAction(
                    ActionKind.TOOL,
                    "Fallback to list_files after code retrieval returned no indexed code.",
                    tool="list_files",
                    arguments={"path": "."},
                )
                report = self._run_tool_action(state, fallback_action)
                if report:
                    return report
                return None
            return self._synthetic_failure(
                state,
                action,
                "Empty code retrieval does not provide sufficient evidence for inspection findings. Use list_files or read_file.",
                "invalid_evidence",
                TaskStatus.FAILED,
            )

        if not state.evidence_exists(
            action.evidence_step_ids,
        ):
            substantive_step_ids = tuple(
                step.id for step in state.steps
                if step.succeeded and not self._is_empty_retrieval_step(step)
            )
            if (
                action.kind is ActionKind.RESPOND
                and not state.validation_required
                and not action.evidence_step_ids
                and substantive_step_ids
            ):
                action = AgentAction(
                    kind=action.kind,
                    reason=action.reason,
                    tool=action.tool,
                    arguments=action.arguments,
                    answer=action.answer,
                    evidence_step_ids=substantive_step_ids,
                )
            else:
                return self._synthetic_failure(
                    state,
                    action,
                    "Final actions require successful evidence_step_ids.",
                    "invalid_evidence",
                    TaskStatus.FAILED,
                )

        pending_inspection = self._pending_inspection_requirements(
            state,
            action.answer or "",
        )
        if pending_inspection:
            return self._reject_completion(
                state,
                action,
                pending_inspection,
                "inspection evidence or report is incomplete",
            )

        for requirement in state.requirements.requirements:
            if requirement.kind is ReqKind.INSPECTION_REPORT:
                requirement.satisfied = True

        for req in state.requirements.requirements:
            if not req.satisfied or not req.description.endswith(" is modified"):
                continue
            target = req.description[:-len(" is modified")].replace("\\", "/").strip()
            if any(
                path.replace("\\", "/").strip() == target
                or path.replace("\\", "/").strip().endswith("/" + target)
                for path in state.changed_paths
            ):
                continue
            if not any(
                step.id in action.evidence_step_ids
                and step.succeeded
                and step.action.tool == "read_file"
                and str((step.action.arguments or {}).get("path", "")).replace("\\", "/").strip()
                == target
                for step in state.steps
            ):
                return self._synthetic_failure(
                    state,
                    action,
                    f"Verified no-op completion requires evidence reading '{target}'.",
                    "invalid_evidence",
                    TaskStatus.FAILED,
                )

        missing_files = self._pending_file_requirements(
            state,
        )

        if missing_files:
            return self._reject_completion(
                state,
                action,
                missing_files,
                (
                    "required inspection target files are missing"
                    if self.current_capability is Capability.INSPECT
                    else "required file modifications or creations are missing"
                ),
            )

        if (
            self.current_capability in {Capability.MODIFY, Capability.SOLVE}
            and not state.changed_paths
            and not any(
                req.satisfied
                and (
                    req.kind is ReqKind.OUTCOME_HOLDS
                    or req.kind is ReqKind.MUST_CHANGE
                    or req.description.endswith(" is modified")
                )
                for req in state.requirements.requirements
            )
        ):
            return self._reject_completion(
                state,
                action,
                ["workspace modification"],
                "A modification task cannot complete without modifying the requested files. Directing to inspection/edit.",
            )

        if action.kind is ActionKind.RESPOND:
            if (
                self.current_capability in {Capability.MODIFY, Capability.SOLVE}
                or state.validation_required
                or any(r.description.endswith(" is modified") for r in state.requirements.requirements)
            ):
                return self._synthetic_failure(
                    state,
                    action,
                    "A workspace-changing task requires proposing file modifications with edit_file and completing with validation, not respond.",
                    "validation_required",
                    TaskStatus.FAILED,
                )

            self._sync_outcome_requirements(
                state,
            )

            pending = state.pending_requirements()

            if pending:
                return self._reject_completion(
                    state,
                    action,
                    pending,
                    "unmet requirements for a respond action",
                )

            return self._accept_final(
                state,
                action,
                TaskStatus.COMPLETED,
            )

        if state.validation_required:
            mutating_steps_count = sum(
                1 for step in state.steps
                if step.action.tool in {"create_file", "edit_file", "delete_file"}
                and step.result.success
                and not step.synthetic
            )

            # Prevent repeating identical validation commands if no files were modified since failure
            if (
                self._last_validation_failures is not None
                and self._workspace_mutations_at_last_validation == mutating_steps_count
            ):
                primary = self._last_validation_failures[0]
                cmd = primary[0]
                error_code = primary[1]
                why = primary[2]
                if error_code == "scoped_test_zero_tests":
                    remediation = (
                        "0 tests were found by the test runner. If tests are written as standalone functions "
                        "without unittest.TestCase, ensure the file includes a __main__ runner block "
                        "(e.g. if __name__ == '__main__': test_...()) or structure tests into unittest.TestCase classes."
                    )
                elif error_code == "python_compile_failed":
                    remediation = "Fix the syntax, import, or compile errors in the modified file using edit_file."
                else:
                    remediation = (
                        "Examine the failure output and modify the source code or test file using edit_file to address the issue before re-validating."
                    )

                message = (
                    f"Validation failure repeated without workspace modifications:\n"
                    f"- Command/Target: {cmd}\n"
                    f"- Error: {why}\n"
                    f"- Remediation: {remediation}"
                )
                state.status = TaskStatus.FAILED
                self.audit.record_step(
                    event_type="recovery_aborted",
                    step_id=len(state.steps) + 1,
                    tool=None,
                    arguments={"command": cmd, "error_code": error_code},
                    status=TaskStatus.FAILED.value,
                    result=message,
                    approval_status="not_required",
                    synthetic=True,
                )
                self._emit_event(
                    "task_failed",
                    step_id=len(state.steps) + 1,
                    status=TaskStatus.FAILED.value,
                    summary=message,
                )
                return self._fail(state, message)

            validation_report = self._validate(
                state,
                profile,
            )

            cancelled = self._cancel_if_requested(state)
            if cancelled:
                return cancelled

            if not validation_report.passed:
                if any(
                    item.result.error_code == "user_rejected"
                    for item in validation_report.results
                ):
                    state.status = TaskStatus.BLOCKED

                    return RuntimeReport(
                        state.status,
                        "Blocked: required validation command approval was rejected.",
                        state,
                    )

                failed_items = [
                    item for item in validation_report.results
                    if not item.result.success
                ]
                current_failure_signatures = [
                    (
                        subprocess.list2cmdline(list(item.check.command))
                        if item.check.command
                        else (item.check.path or item.check.label),
                        item.result.error_code or "",
                        item.result.summary,
                    )
                    for item in failed_items
                ]

                self._last_validation_failures = current_failure_signatures
                self._workspace_mutations_at_last_validation = mutating_steps_count

                if (
                    self.current_capability is Capability.EXECUTE
                    and self.task_capability in {
                        Capability.MODIFY,
                        Capability.SOLVE,
                    }
                ):
                    previous = self.current_capability
                    self.current_capability = Capability.MODIFY
                    self.audit.record_step(
                        event_type="capability_transition",
                        step_id=len(state.steps) + 1,
                        tool=None,
                        arguments=None,
                        status=TaskStatus.PLANNING.value,
                        result=(
                            f"{previous.value} -> {self.current_capability.value}: "
                            "validation failed; returning to the modification "
                            "phase for recovery."
                        ),
                        approval_status="not_required",
                        synthetic=True,
                    )

                return self._consume_recovery(
                    state,
                    "required validation failed",
                )

            state.mark_validated()
            self._last_validation_failures = None

            self._sync_outcome_requirements(
                state,
            )

        if (
            state.validation_required
            or (
                not state.validated
                and state.changed_paths
            )
        ):
            return self._synthetic_failure(
                state,
                action,
                "Required validation has not passed.",
                "validation_required",
                TaskStatus.FAILED,
            )

        self._sync_outcome_requirements(
            state,
        )

        final_pending = state.pending_requirements()

        if final_pending:
            return self._reject_completion(
                state,
                action,
                final_pending,
                "unmet requirements at completion time",
            )

        return self._accept_final(
            state,
            action,
            TaskStatus.COMPLETED,
        )

    def _can_respond_without_evidence(
        self,
        state: TaskState,
        action: AgentAction,
    ) -> bool:
        """Allow analysis-only answers without weakening execution evidence."""

        return (
            action.kind is ActionKind.RESPOND
            and not action.evidence_step_ids
            and not state.steps
            and not state.validation_required
            and not state.changed_paths
            and not state.pending_requirements()
            and self.current_capability
            in {
                Capability.ANSWER,
                Capability.SOLVE,
                Capability.INSPECT,
                Capability.RESEARCH,
            }
        )

    @staticmethod
    def _is_empty_retrieval_step(step: TaskStep) -> bool:
        if step.action.tool == "retrieve_relevant_code":
            summary = (step.result.summary or "").lower()
            return "no relevant indexed code" in summary or '"results": []' in summary
        return False

    def _has_substantive_inspection_evidence(self, state: TaskState) -> bool:
        for step in state.steps:
            if not step.succeeded:
                continue
            if not self._is_empty_retrieval_step(step):
                return True
        return False

    def _refresh_file_requirements(
        self,
        state: TaskState,
    ) -> None:
        for req in state.requirements.requirements:
            if (
                req.satisfied
                or not req.description.endswith(" exists")
            ):
                continue

            target = req.description[
                :-len(" exists")
            ]

            if self._workspace_file_exists(
                target,
            ):
                state.requirements.satisfy(
                    req.description,
                )

    def _add_inspection_requirements(
        self,
        state: TaskState,
        profile: ProjectProfile,
    ) -> None:
        if self.current_capability is not Capability.INSPECT:
            return

        source_requirements = [
            requirement
            for requirement in state.requirements.requirements
            if (
                requirement.description.endswith(" exists")
                and requirement.target
                and requirement.target.lower().endswith(".py")
            )
        ]
        source_paths = list(
            dict.fromkeys(
                [
            requirement.target
            for requirement in source_requirements
            if requirement.target
                ]
                + [
            RequirementParser.normalize_file_path(filename)
            for filename in RequirementParser.FILE_PATTERN.findall(state.task)
            if filename.lower().endswith(
                ".py"
            )
                ]
            )
        )
        if not source_paths:
            return

        existing_requirements = {
            (requirement.kind, requirement.target)
            for requirement in state.requirements.requirements
        }
        existing_paths = {
            requirement.target
            for requirement in state.requirements.requirements
            if requirement.description.endswith(" exists")
        }
        for target in source_paths:
            if target not in existing_paths:
                state.requirements.add(
                    f"{target} exists",
                    target=target,
                )
            for kind, description in (
                (ReqKind.INSPECT_FILE, f"{target} inspected"),
                (ReqKind.INSPECT_DISCOVERY, f"associated tests discovered for {target}"),
            ):
                if (kind, target) not in existing_requirements:
                    state.requirements.add(
                        description,
                        kind=kind,
                        target=target,
                    )

        discovered_paths = (
            profile.relevant_files
            if isinstance(profile.relevant_files, list)
            else []
        )
        for test_path in sorted(
            self._associated_test_paths(set(source_paths), discovered_paths)
        ):
            if (ReqKind.INSPECT_FILE, test_path) not in existing_requirements:
                state.requirements.add(
                    f"{test_path} inspected",
                    kind=ReqKind.INSPECT_FILE,
                    target=test_path,
                )

        if not any(
            requirement.kind is ReqKind.INSPECTION_REPORT
            for requirement in state.requirements.requirements
        ):
            state.requirements.add(
                "substantive inspection report",
                kind=ReqKind.INSPECTION_REPORT,
            )

    def _associated_test_paths(
        self,
        source_paths: set[str],
        discovered_paths: list[str],
    ) -> set[str]:
        python_sources = {
            PurePosixPath(path).as_posix()
            for path in discovered_paths
            if path.lower().endswith(".py")
            and not PurePosixPath(path).name.casefold().startswith("test_")
            and not PurePosixPath(path).stem.casefold().endswith("_test")
        }
        source_counts: dict[str, int] = {}
        for source in python_sources | source_paths:
            name = PurePosixPath(source).stem.casefold()
            source_counts[name] = source_counts.get(name, 0) + 1

        tests: set[str] = set()
        for source in source_paths:
            source_path = PurePosixPath(source)
            stem = source_path.stem.casefold()
            expected_names = {
                f"test_{stem}.py",
                f"{stem}_test.py",
            }
            parents = {
                source_path.parent,
                source_path.parent / "tests",
                PurePosixPath("tests") / source_path.parent,
            }
            if len(discovered_paths) < 200 and source_counts.get(stem) == 1:
                parents.add(PurePosixPath("tests"))

            discovered_by_path = {
                PurePosixPath(path).as_posix().casefold(): PurePosixPath(path).as_posix()
                for path in discovered_paths
            }
            for parent in parents:
                for name in expected_names:
                    candidate = (parent / name).as_posix()
                    existing = discovered_by_path.get(candidate.casefold())
                    if existing is None and self._workspace_file_exists(candidate):
                        existing = candidate
                    if existing is not None:
                        tests.add(existing)
        return tests

    def _update_inspection_requirements(
        self,
        state: TaskState,
        step: TaskStep,
    ) -> None:
        if not step.succeeded:
            return

        tool = step.action.tool
        arguments = step.action.arguments or {}
        path = arguments.get("path")
        normalized_path = (
            RequirementParser.normalize_file_path(path)
            if isinstance(path, str)
            else None
        )

        if tool == "read_file" and normalized_path:
            for requirement in state.requirements.requirements:
                if (
                    requirement.kind is ReqKind.INSPECT_FILE
                    and requirement.target == normalized_path
                ):
                    requirement.satisfied = True

        if tool == "retrieve_relevant_code":
            try:
                payload = json.loads(step.result.summary)
                retrieved_paths = {
                    RequirementParser.normalize_file_path(item["path"])
                    for item in payload.get("results", [])
                    if isinstance(item, dict) and isinstance(item.get("path"), str)
                }
            except (TypeError, ValueError):
                retrieved_paths = set()
            for requirement in state.requirements.requirements:
                if (
                    requirement.kind is ReqKind.INSPECT_DISCOVERY
                    and requirement.target in retrieved_paths
                ):
                    requirement.satisfied = True

        if tool == "list_files" and isinstance(path, str):
            listed_directory = normalized_path
            for requirement in state.requirements.requirements:
                if (
                    requirement.kind is ReqKind.INSPECT_DISCOVERY
                    and requirement.target
                    and PurePosixPath(requirement.target).parent.as_posix()
                    == listed_directory
                ):
                    requirement.satisfied = True

    @staticmethod
    def _inspection_report_sections(answer: str) -> dict[str, str]:
        section_pattern = re.compile(
            r"(?im)^\s*(?:#{1,6}\s*)?"
            r"(Files Inspected|Behaviors Examined|Confirmed Bugs|Potential Risks|"
            r"Missing Test Coverage|Recommendations)\s*:?\s*(.*?)\s*$"
        )
        matches = list(section_pattern.finditer(answer))
        sections: dict[str, str] = {}
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(answer)
            body = " ".join(
                part.strip()
                for part in (match.group(2), answer[match.end():end])
                if part.strip()
            )
            sections[match.group(1).casefold()] = body
        return sections

    def _inspection_report_has_required_sections(
        self,
        state: TaskState,
        answer: str,
    ) -> bool:
        sections = self._inspection_report_sections(answer)
        if not all(
            len(sections.get(name, "").strip()) >= 8
            for name in (
                "files inspected",
                "behaviors examined",
                "confirmed bugs",
                "potential risks",
                "missing test coverage",
                "recommendations",
            )
        ) or sum(len(section) for section in sections.values()) < 120:
            return False

        normalized_files = sections["files inspected"].replace("\\", "/").casefold()
        inspection_targets = [
            requirement.target
            for requirement in state.requirements.requirements
            if requirement.kind is ReqKind.INSPECT_FILE and requirement.target
        ]
        inspection_sources = [
            requirement.target
            for requirement in state.requirements.requirements
            if requirement.kind is ReqKind.INSPECT_DISCOVERY and requirement.target
        ]
        if not all(
            target.casefold() in normalized_files
            for target in inspection_targets
        ):
            return False

        if not set(inspection_targets).difference(inspection_sources):
            coverage_report = sections["missing test coverage"].casefold()
            if not re.search(
                r"\b(?:no|none|unavailable|could not find|not found|not discovered)"
                r"\b.{0,100}\btests?\b"
                r"|\btests?\b.{0,100}\b(?:none|missing|unavailable|not found|not discovered)\b",
                coverage_report,
            ):
                return False

        behavior_report = sections["behaviors examined"].casefold()
        source_symbols: set[str] = set()
        for target in inspection_sources:
            for step in state.steps:
                if (
                    step.succeeded
                    and step.action.tool == "read_file"
                    and RequirementParser.normalize_file_path(
                        str((step.action.arguments or {}).get("path", ""))
                    ) == target
                ):
                    try:
                        tree = ast.parse(step.result.summary)
                    except SyntaxError:
                        continue
                    source_symbols.update(
                        node.name.casefold()
                        for node in ast.walk(tree)
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    )

        operation_aliases = {
            "add": ("addition", "adding"),
            "subtract": ("subtraction", "subtracting"),
            "multiply": ("multiplication", "multiplying"),
            "divide": ("division", "dividing"),
        }
        requested_symbols = {
            symbol
            for symbol in source_symbols
            if re.search(rf"\b{re.escape(symbol)}\b", state.task, re.IGNORECASE)
        }
        for symbol, aliases in operation_aliases.items():
            if symbol in source_symbols and any(
                re.search(rf"\b{alias}\b", state.task, re.IGNORECASE)
                for alias in aliases
            ):
                requested_symbols.add(symbol)

        if requested_symbols:
            return all(
                re.search(rf"\b{re.escape(symbol)}\b", behavior_report)
                for symbol in requested_symbols
            )
        return not source_symbols or any(
            re.search(rf"\b{re.escape(symbol)}\b", behavior_report)
            for symbol in source_symbols
        )

    def _pending_inspection_requirements(
        self,
        state: TaskState,
        answer: str,
    ) -> list[str]:
        pending = [
            requirement.description
            for requirement in state.requirements.requirements
            if (
                not requirement.satisfied
                and requirement.kind
                in {
                    ReqKind.INSPECT_FILE,
                    ReqKind.INSPECT_DISCOVERY,
                }
            )
        ]
        if (
            any(
                requirement.kind is ReqKind.INSPECTION_REPORT
                for requirement in state.requirements.requirements
            )
            and not self._inspection_report_has_required_sections(state, answer)
        ):
            pending.append("substantive inspection report")
        return pending

    def _workspace_file_exists(
        self,
        relative_path: str,
    ) -> bool:
        try:
            resolved = safe_path(
                relative_path,
            )
        except (
            ValueError,
            PermissionError,
            OSError,
        ):
            return False

        if not resolved:
            return False

        return Path(resolved).exists()

    def _pending_file_requirements(
        self,
        state: TaskState,
    ) -> list[str]:
        return [
            req.description
            for req in state.requirements.requirements
            if (
                not req.satisfied
                and (req.description.endswith(" exists") or req.description.endswith(" is modified"))
            )
        ]

    def _requested_test_targets(
        self,
        state: TaskState,
    ) -> list[str]:
        targets: list[str] = []
        candidates: list[str] = []

        for req in state.requirements.requirements:
            if req.kind in {ReqKind.MUST_CHANGE, ReqKind.OUTCOME_HOLDS} and req.target:
                if req.target not in candidates:
                    candidates.append(req.target)
            fname = None
            if req.description.endswith(" exists"):
                fname = req.description[:-len(" exists")]
            elif req.description.endswith(" is modified"):
                fname = req.description[:-len(" is modified")]
            if fname and fname not in candidates:
                candidates.append(fname)

        for p in state.changed_paths:
            if p not in candidates:
                candidates.append(p)

        for filename in candidates:
            if not filename.lower().endswith(".py"):
                continue

            base = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
            has_tests = ValidationEngine._python_target_has_tests(filename)

            is_name_match = (
                base.startswith(self.TEST_FILE_PREFIXES)
                or filename.endswith(self.TEST_FILE_SUFFIXES)
                or base.startswith("test")
            )

            if has_tests or is_name_match:
                if filename not in targets:
                    targets.append(filename)

        return targets

    def _run_pending_validation_obligation(
        self,
        state: TaskState,
        profile: ProjectProfile,
    ) -> RuntimeReport | None:
        pending = [
            requirement
            for requirement in state.requirements.requirements
            if not requirement.satisfied
        ]
        if not pending or not all(
            requirement.kind is ReqKind.TESTS_PASS
            or requirement.description == "validation passes"
            for requirement in pending
        ):
            return None

        if state.validated:
            return self._fail(
                state,
                "Required tests did not produce successful non-empty test evidence for every requested target.",
            )

        mutating_steps_count = sum(
            1 for step in state.steps
            if step.action.tool in {"create_file", "edit_file", "delete_file"}
            and step.result.success
            and not step.synthetic
        )
        if (
            self._last_validation_failures is not None
            and self._workspace_mutations_at_last_validation == mutating_steps_count
        ):
            return None

        report = self._validate(state, profile)
        if any(
            item.result.error_code in {"user_rejected", "approval_rejected"}
            for item in report.results
        ):
            state.status = TaskStatus.BLOCKED
            return RuntimeReport(
                state.status,
                "Blocked: required validation command approval was rejected.",
                state,
            )

        if not report.passed:
            failed_items = [
                item for item in report.results
                if not item.result.success
            ]
            if not failed_items:
                return self._fail(
                    state,
                    "Required tests failed without a failure result. Inspect the validation report.",
                )
            self._last_validation_failures = [
                (
                    subprocess.list2cmdline(list(item.check.command))
                    if item.check.command
                    else (item.check.path or item.check.label),
                    item.result.error_code or "",
                    item.result.summary,
                )
                for item in failed_items
            ]
            self._workspace_mutations_at_last_validation = mutating_steps_count
            return None

        state.mark_validated()
        self._sync_outcome_requirements(state)
        if any(
            not requirement.satisfied
            and requirement.kind is ReqKind.TESTS_PASS
            for requirement in state.requirements.requirements
        ):
            return self._fail(
                state,
                "Required tests did not produce successful non-empty test evidence for every requested target.",
            )
        return None

    @staticmethod
    def _verify_expected_outcome(
        content: str,
        expected_symbol: str | None,
        expected_expression: str | None,
        expected_test: bool,
    ) -> bool:
        if not expected_symbol and not expected_test:
            return False

        try:
            tree = ast.parse(content)
            expected_tree = (
                ast.parse(expected_expression, mode="eval").body
                if expected_expression
                else None
            )
        except SyntaxError:
            return False

        found_symbol = not expected_symbol
        found_expression = not expected_expression
        found_test = not expected_test

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == expected_symbol:
                    found_symbol = True
                    if expected_tree is not None:
                        returns: list[ast.Return] = []
                        pending_nodes: list[ast.AST] = list(node.body)
                        while pending_nodes:
                            child = pending_nodes.pop()
                            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                continue
                            if isinstance(child, ast.Return):
                                returns.append(child)
                            pending_nodes.extend(ast.iter_child_nodes(child))
                        found_expression = bool(returns) and all(
                            child.value is not None
                            and ast.dump(child.value, include_attributes=False)
                            == ast.dump(expected_tree, include_attributes=False)
                            for child in returns
                        )
                if node.name.startswith("test_"):
                    found_test = True
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                if any(
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and member.name.startswith("test_")
                    for member in node.body
                ):
                    found_test = True

        return found_symbol and found_expression and found_test

    @staticmethod
    def _verify_requested_elements(
        task: str,
        content: str,
        require_explicit: bool = False,
    ) -> bool:
        """Verify that any explicitly requested functions or classes are present in the saved content."""
        stopwords = {
            "a", "the", "new", "this", "function", "class", "named", "called",
            "test", "tests", "file", "method", "an", "existing", "unit",
        }

        # Match function requests: e.g. "add a function named subtract(a, b)", "define function `add`"
        verified_any = False
        fn_matches = re.finditer(
            r"\b(?:add(?:ing)?|implement(?:ing)?|create|creating|define|defining)\s+(?:a\s+)?(?:new\s+)?(?:function\s+)?(?:named\s+|called\s+)?(?:[`'\"]?)([a-zA-Z_]\w*)\s*(?:\([^)]*\))?(?:[`'\"]?)",
            task,
            re.IGNORECASE,
        )
        for m in fn_matches:
            fn_name = m.group(1)
            if fn_name.lower() in stopwords:
                continue
            verified_any = True
            if not re.search(rf"\bdef\s+{re.escape(fn_name)}\b", content):
                return False

        # Match class requests: e.g. "create a class named TestAdd", "add class `Calculator`"
        class_matches = re.finditer(
            r"\b(?:add(?:ing)?|implement(?:ing)?|create|creating|define|defining)\s+(?:a\s+)?(?:new\s+)?class\s+(?:named\s+|called\s+)?(?:[`'\"]?)([a-zA-Z_]\w*)(?:[`'\"]?)",
            task,
            re.IGNORECASE,
        )
        for m in class_matches:
            class_name = m.group(1)
            if class_name.lower() in stopwords:
                continue
            verified_any = True
            if not re.search(rf"\bclass\s+{re.escape(class_name)}\b", content):
                return False

        # Verify unit test presence if explicitly requested in task
        test_match = re.search(
            r"\badd\s+(?:a\s+)?(?:unit\s+)?test\s+(?:verifying\s+(?:that\s+)?|for\s+)?([`'\"]?)([a-zA-Z_]\w*)",
            task,
            re.IGNORECASE,
        )
        if test_match:
            target_name = test_match.group(2)
            if target_name.lower() not in stopwords:
                verified_any = True
                has_target_test = bool(
                    re.search(rf"\b(?:def\s+test_.*{re.escape(target_name)}|class\s+Test.*{re.escape(target_name)}|self\.assert.*{re.escape(target_name)})", content, re.IGNORECASE)
                )
                if not has_target_test:
                    return False
        elif re.search(r"\badd\s+(?:a\s+)?(?:unit\s+)?test\b", task, re.IGNORECASE):
            verified_any = True
            has_test = bool(
                re.search(r"\bclass\s+Test|\bdef\s+test_", content, re.IGNORECASE)
            )
            if not has_test:
                return False

        return verified_any or not require_explicit

    def _sync_outcome_requirements(
        self,
        state: TaskState,
    ) -> None:
        # Synchronize file modification requirements
        for req in state.requirements.requirements:
            if req.satisfied or not (
                req.kind is ReqKind.MUST_CHANGE
                or req.description.endswith(" is modified")
            ):
                continue
            target = req.target or req.description[:-len(" is modified")]
            norm_target = target.replace("\\", "/").strip()
            # 1. Require a mutation or a successful read of this exact target
            is_changed = any(
                cp.replace("\\", "/").strip() == norm_target
                or cp.replace("\\", "/").strip().endswith("/" + norm_target)
                for cp in state.changed_paths
            )
            no_op_read = not is_changed and any(
                step.succeeded
                and step.action.tool == "read_file"
                and str((step.action.arguments or {}).get("path", "")).replace("\\", "/").strip()
                == norm_target
                for step in state.steps
            )
            if not is_changed and not no_op_read:
                continue

            # 2. File must exist on disk
            try:
                p = safe_path(target)
            except Exception:
                p = None
            if not p or not p.exists() or not p.is_file():
                continue

            # 3. Content must differ from initial snapshot
            try:
                current_content = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue

            initial_content = getattr(self, "_initial_file_snapshots", {}).get(target)
            if is_changed and initial_content is not None and current_content == initial_content:
                continue
            if (
                not is_changed
                and (
                    initial_content is None
                    or current_content != initial_content
                    or not self._verify_requested_elements(
                        state.task,
                        current_content,
                        require_explicit=True,
                    )
                )
            ):
                continue

            # 4. If specific function or class was requested in task, verify it exists
            if not self._verify_requested_elements(state.task, current_content):
                continue
            if req.expected_symbol and not self._verify_expected_outcome(
                current_content,
                req.expected_symbol,
                req.expected_expression,
                req.expected_test,
            ):
                continue

            state.requirements.satisfy(req.description)
            if not is_changed:
                state.validation_required = True

        for req in state.requirements.requirements:
            if req.satisfied or req.kind is not ReqKind.OUTCOME_HOLDS or not req.target:
                continue
            target = req.target.replace("\\", "/").strip()
            has_target_read = any(
                step.succeeded
                and step.action.tool == "read_file"
                and str((step.action.arguments or {}).get("path", "")).replace("\\", "/").strip()
                == target
                for step in state.steps
            )
            if not has_target_read:
                continue
            try:
                path = safe_path(req.target)
                current_content = (
                    path.read_text(encoding="utf-8", errors="replace")
                    if path and path.is_file()
                    else None
                )
            except (OSError, ValueError, PermissionError):
                current_content = None

            if current_content is not None and self._verify_expected_outcome(
                current_content,
                req.expected_symbol,
                req.expected_expression,
                req.expected_test,
            ):
                state.requirements.satisfy(req.description)
                state.requirements.satisfy(f"{req.target} exists")

        if not state.validated:
            return

        test_targets = self._requested_test_targets(state)
        has_tests_req = any(
            req.kind is ReqKind.TESTS_PASS or req.description == "tests pass"
            for req in state.requirements.requirements
        )

        if has_tests_req:
            has_zero_test_failure = any(
                step.result.error_code in {"scoped_test_zero_tests", "scoped_pytest_zero_passed"}
                for step in state.steps
            )
            if has_zero_test_failure:
                for req in state.requirements.requirements:
                    if req.description == "validation passes":
                        state.requirements.satisfy("validation passes")
                return

            test_steps = [
                step for step in state.steps
                if step.action.tool in {"run_terminal", "validation"}
                and step.result.success
                and (
                    step.result.data.get("tests_run", 0) > 0
                    or step.result.data.get("tests_passed", 0) > 0
                )
            ]
            if not test_steps:
                for req in state.requirements.requirements:
                    if req.description == "validation passes":
                        state.requirements.satisfy("validation passes")
                return

            if test_targets:
                tested_targets = {
                    str(step.result.data.get("target"))
                    for step in test_steps
                    if step.result.data and step.result.data.get("target")
                }
                normalized_targets = {
                    t.replace("\\", "/").rsplit("/", 1)[-1]
                    for t in test_targets
                }
                normalized_tested_targets = {
                    target.replace("\\", "/").rsplit("/", 1)[-1]
                    for target in tested_targets
                }
                if not normalized_targets.issubset(normalized_tested_targets):
                    for req in state.requirements.requirements:
                        if req.description == "validation passes":
                            state.requirements.satisfy("validation passes")
                    return

        for req in state.requirements.requirements:
            if req.satisfied:
                continue

            if req.description in {
                "validation passes",
                "tests pass",
            }:
                state.requirements.satisfy(
                    req.description,
                )

    def _reject_completion(
        self,
        state: TaskState,
        action: AgentAction,
        pending: list[str],
        reason: str,
    ) -> RuntimeReport | None:
        pending_requirements = [
            requirement
            for requirement in state.requirements.requirements
            if not requirement.satisfied and requirement.description in pending
        ]
        next_steps: list[str] = []
        for requirement in pending_requirements:
            if requirement.kind is ReqKind.OUTCOME_HOLDS and requirement.target:
                next_steps.append(f"read_file '{requirement.target}' and verify the requested outcome")
            elif requirement.kind is ReqKind.MUST_CHANGE and requirement.target:
                next_steps.append(f"propose the required edit to '{requirement.target}'")
            elif requirement.kind is ReqKind.TESTS_PASS:
                next_steps.append("the runtime will run the requested tests after other outcomes are verified")
            elif (
                self.current_capability is Capability.INSPECT
                and requirement.description.endswith(" exists")
            ):
                target = requirement.description[:-len(" exists")]
                next_steps.append(
                    f"use list_files or read_file to verify inspection target '{target}'"
                )
            elif requirement.kind is ReqKind.INSPECT_FILE and requirement.target:
                next_steps.append(f"read_file '{requirement.target}' and inspect its contents")
            elif requirement.kind is ReqKind.INSPECT_DISCOVERY and requirement.target:
                parent = PurePosixPath(requirement.target).parent.as_posix()
                next_steps.append(
                    f"retrieve relevant code for '{requirement.target}' or list_files for '{parent}' to discover associated tests"
                )
            elif requirement.kind is ReqKind.INSPECTION_REPORT:
                next_steps.append(
                    "provide separate sections for files inspected, behaviors examined, confirmed bugs, potential risks, missing test coverage, and recommendations"
                )
        result = ToolResult(
            False,
            (
                "REJECTED. Missing: "
                + ", ".join(pending)
                + (
                    ". Required next action: " + "; ".join(next_steps) + "."
                    if next_steps
                    else "."
                )
            ),
            error_code="requirements_pending",
        )

        step = state.add_step(
            action,
            result,
            TaskStatus.NO_PROGRESS,
            synthetic=True,
        )

        self.audit.record_step(
            event_type="completion_rejected",
            step_id=step.id,
            tool=None,
            arguments=action.to_dict(),
            status=TaskStatus.NO_PROGRESS.value,
            result=result.summary,
            approval_status="not_executed",
            synthetic=True,
        )

        return self._consume_recovery(
            state,
            f"{reason}: {pending}",
        )

    def _validate(
        self,
        state: TaskState,
        profile: ProjectProfile,
    ) -> ValidationReport:
        state.status = TaskStatus.VALIDATING

        test_targets = self._requested_test_targets(
            state,
        )

        no_op_targets: set[str] = set()
        for req in state.requirements.requirements:
            if not req.satisfied or not req.description.endswith(" is modified"):
                continue
            target = req.description[:-len(" is modified")]
            normalized_target = target.replace("\\", "/").strip()
            if not any(
                path.replace("\\", "/").strip() == normalized_target
                or path.replace("\\", "/").strip().endswith("/" + normalized_target)
                for path in state.changed_paths
            ):
                no_op_targets.add(target)
        plan = self.validator.plan(
            sorted(state.changed_paths | no_op_targets),
            profile,
            test_targets=test_targets,
        )

        self._emit_event(
            "validation_started",
            step_id=len(state.steps) + 1,
            status=state.status.value,
            summary=f"{len(plan.checks)} validation checks planned.",
            checks=[item.label for item in plan.checks],
        )

        self.audit.record_step(
            event_type="validation_planned",
            step_id=len(state.steps) + 1,
            tool="run_terminal",
            arguments={
                "checks": [
                    item.label
                    for item in plan.checks
                ]
            },
            status=state.status.value,
            result=(
                f"{len(plan.checks)} validation checks planned."
            ),
            approval_status="as_required",
            synthetic=True,
        )

        report = self.validator.execute(
            plan,
            self.registry,
            cancel_requested=self._cancel_requested,
        )

        for item in report.results:
            action = AgentAction(
                ActionKind.TOOL,
                item.check.label,
                tool=(
                    "run_terminal"
                    if item.check.command
                    else "validation"
                ),
                arguments={},
            )

            status = (
                TaskStatus.VALIDATED
                if item.result.success
                else TaskStatus.FAILED
            )

            step = state.add_step(
                action,
                item.result,
                status,
                synthetic=True,
            )

            self.audit.record_step(
                event_type="validation_executed",
                step_id=step.id,
                tool=action.tool,
                arguments={
                    "path": item.check.path,
                    "command": item.check.command,
                },
                status=status.value,
                result=item.result.summary,
                approval_status=(
                    "as_required"
                    if item.check.command
                    else "not_required"
                ),
                synthetic=True,
            )

            self._emit_event(
                "validation_completed",
                step_id=step.id,
                status=status.value,
                summary=item.result.summary,
                success=item.result.success,
                target=item.check.target,
            )

        return report

    def _cancel_if_requested(
        self,
        state: TaskState,
    ) -> RuntimeReport | None:
        if not self._cancel_requested():
            return None

        message = "Task cancelled by user."
        state.cancel(message)

        self.audit.record_step(
            event_type="task_cancelled",
            step_id=len(state.steps),
            tool=None,
            arguments=None,
            status=state.status.value,
            result=message,
            approval_status="not_required",
            synthetic=True,
        )
        self._emit_event(
            "task_cancelled",
            step_id=len(state.steps),
            status=state.status.value,
            summary=message,
            success=False,
        )

        return RuntimeReport(
            state.status,
            message,
            state,
        )

    def _build_final_answer(
        self,
        state: TaskState,
        action: AgentAction,
    ) -> str:
        if any(
            requirement.kind is ReqKind.INSPECTION_REPORT
            for requirement in state.requirements.requirements
        ):
            answer = (action.answer or "Inspection completed.").strip()
            inspected_files = sorted(
                requirement.target
                for requirement in state.requirements.requirements
                if requirement.kind is ReqKind.INSPECT_FILE
                and requirement.target
                and requirement.satisfied
            )
            verification = (
                "Runtime verification: files inspected: "
                + ", ".join(inspected_files)
                + "."
                if inspected_files
                else "Runtime verification: no source files were inspected."
            )
            modification_status = (
                "No files were modified."
                if not state.changed_paths
                else "Workspace changes were recorded: "
                + ", ".join(sorted(state.changed_paths))
                + "."
            )
            return f"{answer}\n\n{verification} {modification_status}"

        satisfied = [
            req.description
            for req in state.requirements.requirements
            if req.satisfied
        ]

        validation_evidence = [
            step.result.summary.strip()
            for step in state.steps
            if (
                step.status is TaskStatus.VALIDATED
                and step.result.summary
            )
        ]

        if not satisfied and not validation_evidence:
            raw_answer = (
                action.answer
                or "Task completed."
            ).strip()
            if self.current_capability is Capability.INSPECT:
                return self._ensure_inspection_sections(raw_answer, state)
            return raw_answer

        parts: list[str] = []

        if satisfied:
            parts.append(
                "Verified: "
                + "; ".join(satisfied)
                + "."
            )

        if state.changed_paths:
            parts.append(
                "Changed files: "
                + ", ".join(
                    sorted(state.changed_paths)
                )
                + "."
            )

        if validation_evidence:
            parts.append(
                "Validation evidence: "
                + " | ".join(
                    validation_evidence[-3:]
                )
                + "."
            )

        return " ".join(parts)

    @staticmethod
    def _ensure_inspection_sections(raw_answer: str, state: TaskState) -> str:
        from project.inspection import format_multi_step_inspection_report, extract_file_names

        observed_files: list[str] = []
        inspected_files: dict[str, str] = {}

        for step in state.steps:
            if not step.succeeded:
                continue
            if step.action.tool == "list_files":
                summary = str(step.result.summary or "")
                for name in extract_file_names(summary):
                    if name and name not in observed_files:
                        observed_files.append(name)
            elif step.action.tool == "read_file":
                p = (step.action.arguments or {}).get("path")
                if p:
                    content = str(step.result.summary or "")
                    inspected_files[p] = content

        if inspected_files:
            return format_multi_step_inspection_report(
                observed_files, inspected_files, raw_answer=raw_answer, task=state.task
            )

        import re
        has_verified = bool(re.search(r"\bverified\s+findings\b|\bverified\b", raw_answer, re.I))
        has_inferences = bool(re.search(r"\binferences?\b", raw_answer, re.I))
        has_unknowns = bool(re.search(r"\bunknowns?\b", raw_answer, re.I))

        if has_verified and has_inferences and has_unknowns:
            return raw_answer

        sections: list[str] = []
        sections.append("### Verified Findings")
        if raw_answer:
            sections.append(raw_answer)
        elif observed_files:
            sections.append(
                "Observed workspace files: " + ", ".join(observed_files[:15]) + "."
            )
        else:
            sections.append("Workspace structure inspected via available read-only tools.")

        sections.append("### Inferences")
        sections.append(
            "Inferences: Project structure, entry points, and roles are inferred from observed filenames and contents; runtime behavior may differ."
        )

        sections.append("### Unknowns")
        sections.append(
            "Unknowns: Frontend-to-backend communication, unindexed external components, or remote services could not be verified in this workspace."
        )

        return "\n\n".join(sections)

    def _accept_final(
        self,
        state: TaskState,
        action: AgentAction,
        status: TaskStatus,
    ) -> RuntimeReport:
        if status is TaskStatus.COMPLETED:
            # 1. Enforce rejection invariant: rejected actions must remain blocked, never completed
            if any(
                step.result.error_code in {"user_rejected", "approval_rejected"}
                or step.status is TaskStatus.BLOCKED
                for step in state.steps
            ) or state.status is TaskStatus.BLOCKED:
                return RuntimeReport(
                    TaskStatus.BLOCKED,
                    "Task cannot complete: a required action was rejected by the user.",
                    state,
                )

            # 2. Synchronize all outcome requirements first
            self._sync_outcome_requirements(state)

            # 3. Check for any pending requirements
            pending = state.pending_requirements()
            if pending:
                result = ToolResult(
                    False,
                    "Completion rejected; unmet requirements: " + ", ".join(pending),
                    error_code="requirements_pending",
                )
                state.add_step(
                    action,
                    result,
                    TaskStatus.NO_PROGRESS,
                    synthetic=True,
                )
                return RuntimeReport(
                    TaskStatus.NO_PROGRESS,
                    f"Completion rejected; unmet requirements: {', '.join(pending)}",
                    state,
                )

            # 4. Check workspace-modification invariant
            if not self._can_respond_without_evidence(state, action):
                has_mod_requirement = any(
                    r.description.endswith(" is modified")
                    for r in state.requirements.requirements
                )
                is_mutation_task = (
                    self.current_capability is Capability.MODIFY
                    or has_mod_requirement
                )
                if (
                    is_mutation_task
                    and not state.changed_paths
                    and not any(
                        req.satisfied
                        and (
                            req.kind is ReqKind.OUTCOME_HOLDS
                            or req.kind is ReqKind.MUST_CHANGE
                            or req.description.endswith(" is modified")
                        )
                        for req in state.requirements.requirements
                    )
                ):
                    result = ToolResult(
                        False,
                        "Completion rejected; workspace modification task has not modified any files.",
                        error_code="modification_required",
                    )
                    state.add_step(
                        action,
                        result,
                        TaskStatus.NO_PROGRESS,
                        synthetic=True,
                    )
                    return RuntimeReport(
                        TaskStatus.NO_PROGRESS,
                        "Completion rejected; workspace modification task has not modified any files.",
                        state,
                    )

            # 5. Check validation invariant
            if state.validation_required and not state.validated:
                result = ToolResult(
                    False,
                    "Completion rejected; required validation has not passed.",
                    error_code="validation_required",
                )
                state.add_step(
                    action,
                    result,
                    TaskStatus.FAILED,
                    synthetic=True,
                )
                return RuntimeReport(
                    TaskStatus.FAILED,
                    "Completion rejected; required validation has not passed.",
                    state,
                )

        final_answer = self._build_final_answer(
            state,
            action,
        )

        result = ToolResult(
            True,
            final_answer,
        )

        step = state.add_step(
            action,
            result,
            status,
            synthetic=True,
        )

        state.complete(
            final_answer,
        )

        self.audit.record_step(
            event_type="task_completed",
            step_id=step.id,
            tool=None,
            arguments=action.to_dict(),
            status=state.status.value,
            result=state.final_answer or "",
            approval_status="not_required",
            synthetic=True,
        )

        self._emit_event(
            "task_completed",
            step_id=step.id,
            status=state.status.value,
            summary=state.final_answer or "",
            answer=state.final_answer or "",
            success=True,
        )

        if self._current_conversation is not None and state.final_answer:
            self._current_conversation.add_assistant_message(state.final_answer)

        return RuntimeReport(
            state.status,
            state.final_answer or "",
            state,
        )

    def _consume_recovery(
        self,
        state: TaskState,
        reason: str,
    ) -> RuntimeReport | None:
        decision = self.recovery.register(
            reason,
        )

        self.audit.record_step(
            event_type="recovery_registered",
            step_id=len(state.steps),
            tool=None,
            arguments=None,
            status=state.status.value,
            result=(
                f"{decision.attempts_used}/"
                f"{self.RECOVERY_LIMIT}: "
                f"{reason}"
            ),
            approval_status="not_required",
            synthetic=True,
        )

        if decision.exhausted:
            return self._fail(
                state,
                (
                    f"Recovery limit ({self.RECOVERY_LIMIT}) "
                    f"exhausted: {reason}"
                ),
            )

        return None

    def _existing_creation_targets_from_listing(
        self,
        state: TaskState,
        action: AgentAction,
        listing: str,
    ) -> list[str]:
        if (
            self.current_capability
            not in {Capability.MODIFY, Capability.SOLVE, Capability.EXECUTE}
            or not RequirementParser._has_affirmative_edit(
                r"\b(?:create|creating|generate|generating|make|write)\b",
                state.task,
            )
        ):
            return []

        list_path = (action.arguments or {}).get("path", ".")
        if not isinstance(list_path, str):
            return []
        listed_directory = PurePosixPath(
            RequirementParser.normalize_file_path(list_path)
        )
        listed_files = {
            line[len("[FILE] "):].strip()
            for line in listing.splitlines()
            if line.startswith("[FILE] ")
        }

        existing: list[str] = []
        for requirement in state.requirements.requirements:
            if not requirement.description.endswith(" exists"):
                continue
            target = requirement.target or requirement.description[:-len(" exists")]
            target_path = PurePosixPath(target.replace("\\", "/"))
            if (
                target_path.parent == listed_directory
                and target_path.name in listed_files
            ):
                existing.append(target)
        return existing

    def _synthetic_failure(
        self,
        state: TaskState,
        action: AgentAction,
        message: str,
        code: str,
        status: TaskStatus,
    ) -> RuntimeReport:
        result = ToolResult(
            False,
            message,
            error_code=code,
        )

        step = state.add_step(
            action,
            result,
            status,
            synthetic=True,
        )

        self.audit.record_step(
            event_type="action_blocked",
            step_id=step.id,
            tool=action.tool,
            arguments=action.to_dict(),
            status=status.value,
            result=message,
            approval_status="not_executed",
            synthetic=True,
        )

        if status is TaskStatus.BLOCKED:
            return RuntimeReport(
                status,
                "Blocked: " + message,
                state,
            )

        return self._fail(
            state,
            message,
        )

    def _fail(
        self,
        state: TaskState,
        message: str,
    ) -> RuntimeReport:
        state.fail(
            message,
        )

        self.audit.record_step(
            event_type="task_failed",
            step_id=len(state.steps),
            tool=None,
            arguments=None,
            status=state.status.value,
            result=message,
            approval_status="not_required",
            synthetic=True,
        )

        self._emit_event(
            "task_failed",
            step_id=len(state.steps),
            status=state.status.value,
            summary=message,
            success=False,
        )

        return RuntimeReport(
            state.status,
            message,
            state,
        )

    def _is_safe_file_inventory_task(
        self,
        state: TaskState,
    ) -> bool:
        # 1. Never intercept modification, solve, or execution capabilities
        if self.current_capability in {Capability.MODIFY, Capability.SOLVE, Capability.EXECUTE}:
            return False

        # 2. Never intercept if any mutation, creation, test, or approval requirements exist
        if any(
            r.description.endswith(" is modified")
            or r.description.endswith(" exists")
            or r.description in {"tests pass", "validation passes", "approval granted before mutation"}
            for r in state.requirements.requirements
        ):
            return False

        return self._is_file_inventory_task(state.task)

    @staticmethod
    def _is_file_inventory_task(
        task: str,
    ) -> bool:
        text = task.lower()

        # Reject if the task mentions creating, editing, writing, or modifying files
        mutation_keywords = (
            "create",
            "edit",
            "modify",
            "update",
            "change",
            "fix",
            "patch",
            "refactor",
            "add",
            "write",
            "delete",
            "remove",
            "implement",
            "build",
        )
        if any(re.search(rf"\b{re.escape(kw)}\b", text) for kw in mutation_keywords):
            return False

        # Only genuine read-only inventory requests qualify
        is_explicit = bool(
            re.search(
                r"^\s*(?:list|show|get|display|what(?:\s+are)?|give\s+me)\s+(?:all\s+)?(?:the\s+)?(?:files|contents|directory|inventory)\b"
                r"|\b(?:file\s+inventory|directory\s+listing|list\s+(?:all\s+)?(?:the\s+)?files)\b",
                text,
            )
        )
        has_scope = "workspace" in text or "repository" in text or "project" in text

        return is_explicit and has_scope
