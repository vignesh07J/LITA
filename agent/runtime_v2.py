"""Dependency-free, deterministic coding-agent runtime for Lita."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ollama

from agent.contracts import ToolResult
from core.config import MODEL_NAME
from project.discovery import ProjectDiscovery
from security.audit import AuditLogger
from tools.files import create_file, delete_file, edit_file, list_files, read_file
from tools.python import inspect_python
from tools.safe_terminal import run_safe_terminal
from validation.engine import ValidationEngine


@dataclass
class RuntimeStep:
    number: int
    action: str
    tool: str
    arguments: dict[str, Any]
    result: ToolResult
    duration_ms: int


@dataclass
class RuntimeReport:
    task: str
    status: str
    message: str
    steps: list[RuntimeStep] = field(default_factory=list)
    changed_paths: list[str] = field(default_factory=list)


class CodingAgentRuntime:
    """One-action-at-a-time runtime: model proposes; runtime enforces."""

    MAX_TOTAL_STEPS = 24
    MAX_RECOVERY_STEPS = 6
    MAX_SAME_FINGERPRINT = 2
    _TOOLS = {
        "list_files": list_files, "read_file": read_file, "create_file": create_file,
        "edit_file": edit_file, "delete_file": delete_file, "inspect_python": inspect_python,
        "run_terminal": run_safe_terminal,
    }
    _WRITE_TOOLS = {"create_file", "edit_file", "delete_file"}

    def __init__(self, model: str | None = None) -> None:
        self.model = model or os.getenv("LITA_MODEL") or MODEL_NAME
        self.discovery = ProjectDiscovery()
        self.validator = ValidationEngine(self.discovery)
        self.audit = AuditLogger()

    def run(self, task: str) -> RuntimeReport:
        task = task.strip()
        if not task:
            return RuntimeReport(task, "failed", "Task cannot be empty.")
        profile = self.discovery.discover()
        history: list[dict[str, Any]] = []
        steps: list[RuntimeStep] = []
        changed_paths: list[str] = []
        fingerprints: Counter[str] = Counter()
        recovery_steps = 0
        self.audit.write("task_started", task=task, project=profile.summary())
        for number in range(1, self.MAX_TOTAL_STEPS + 1):
            decision = self._decide(task, profile.summary(), history, changed_paths)
            if isinstance(decision, str):
                return self._finish(task, "failed", decision, steps, changed_paths)
            tool, arguments, action = decision
            if tool == "done":
                return self._complete(task, steps, changed_paths)
            authorization_error = self._authorize(tool, arguments)
            if authorization_error:
                result = ToolResult(False, authorization_error, error_code="policy_denied")
            else:
                fingerprint = json.dumps([tool, arguments], sort_keys=True, default=str)
                fingerprints[fingerprint] += 1
                if fingerprints[fingerprint] > self.MAX_SAME_FINGERPRINT:
                    result = ToolResult(False, "Repeated action blocked. Inspect the latest result and choose a different strategy.", error_code="repetition_blocked")
                else:
                    started = time.perf_counter()
                    result = self._execute(tool, arguments)
                    duration_ms = int((time.perf_counter() - started) * 1000)
                    step = RuntimeStep(number, action, tool, arguments, result, duration_ms)
                    steps.append(step)
                    self.audit.write("tool_finished", step=number, action=action, tool=tool, arguments=arguments, result=result.to_history(), duration_ms=duration_ms, approval_required=tool in self._WRITE_TOOLS or tool == "run_terminal")
                    if result.success and tool in self._WRITE_TOOLS and not result.data.get("no_op"):
                        changed_paths.extend(result.changed_paths)
                    history.append(self._history_item(step))
                    if result.success:
                        continue
                    recovery_steps += 1
                    if recovery_steps > self.MAX_RECOVERY_STEPS:
                        return self._finish(task, "failed", "Recovery budget exhausted after repeated failures. See the audit log for evidence.", steps, changed_paths)
                    continue
            step = RuntimeStep(number, action, tool, arguments, result, 0)
            steps.append(step)
            history.append(self._history_item(step))
            recovery_steps += 1
        return self._finish(task, "failed", f"Step budget ({self.MAX_TOTAL_STEPS}) exhausted without verified completion.", steps, changed_paths)

    def _complete(self, task: str, steps: list[RuntimeStep], changed_paths: list[str]) -> RuntimeReport:
        validation = self.validator.validate_files(changed_paths)
        failed = [item.summary for item in validation if not item.success]
        if failed:
            return self._finish(task, "failed", "Validation failed: " + " | ".join(failed), steps, changed_paths)
        if changed_paths:
            return self._finish(task, "completed", "Changes were verified with file-type-aware validation. Project-level tests still require an approved command when available.", steps, changed_paths)
        return self._finish(task, "completed", "Task completed without workspace changes.", steps, changed_paths)

    def _execute(self, tool: str, arguments: dict[str, Any]) -> ToolResult:
        if tool == "inspect_python" and not str(arguments.get("path", "")).lower().endswith(".py"):
            return ToolResult(False, "inspect_python accepts only .py files.", error_code="file_type_mismatch")
        try:
            text = str(self._TOOLS[tool](**arguments))
        except Exception as error:
            return ToolResult(False, f"Tool exception: {error}", error_code="tool_exception")
        lower = text.lower()
        failures = ("error:", "access denied", "does not exist", "not a file", "not a directory", "failed to", "rejected", "timed out", "exit code: 1", "exit code: 2", "verification failed")
        if any(marker in lower for marker in failures):
            return ToolResult(False, text, error_code="tool_failed")
        no_op = "no changes were necessary" in lower
        return ToolResult(True, text, data={"no_op": no_op}, changed_paths=[str(arguments["path"])] if tool in self._WRITE_TOOLS else [])

    def _authorize(self, tool: str, arguments: dict[str, Any]) -> str | None:
        if tool not in self._TOOLS:
            return f"Tool '{tool}' is not registered."
        if not isinstance(arguments, dict):
            return "Tool arguments must be a JSON object."
        if tool in {"read_file", "create_file", "edit_file", "delete_file", "inspect_python"} and not isinstance(arguments.get("path"), str):
            return f"{tool} requires a string path."
        return None

    def _decide(self, task: str, project: str, history: list[dict[str, Any]], changed_paths: list[str]) -> tuple[str, dict[str, Any], str] | str:
        prompt = {"task": task, "project": project, "changed_paths": changed_paths[-12:], "recent_history": history[-8:], "tools": list(self._TOOLS), "rules": ["Return one JSON object: action, tool, arguments.", "Inspect before editing.", "Never use create_file when a target may exist; read it first.", "On failure inspect relevant evidence before retrying.", "Use done only when the requested outcome is achieved.", "Do not propose installs; those require a separate approval workflow."]}
        try:
            response = ollama.chat(model=self.model, messages=[{"role": "system", "content": "You are Lita's coding decision component. The runtime, not you, enforces safety and validation."}, {"role": "user", "content": json.dumps(prompt)}], format="json", options={"num_ctx": 8192}, think=False)
            data = json.loads(response.message.content)
        except Exception as error:
            return f"Decision model failed: {error}"
        if not isinstance(data, dict) or not isinstance(data.get("tool"), str) or not isinstance(data.get("action"), str) or not isinstance(data.get("arguments", {}), dict):
            return "Decision model returned an invalid action schema."
        return data["tool"].strip(), data.get("arguments", {}), data["action"].strip()

    @staticmethod
    def _history_item(step: RuntimeStep) -> dict[str, Any]:
        return {"step": step.number, "action": step.action, "tool": step.tool, "arguments": step.arguments, "result": step.result.summary[-1500:], "success": step.result.success, "error_code": step.result.error_code}

    def _finish(self, task: str, status: str, message: str, steps: list[RuntimeStep], changed_paths: list[str]) -> RuntimeReport:
        self.audit.write("task_finished", task=task, status=status, message=message, changed_paths=sorted(set(changed_paths)))
        return RuntimeReport(task, status, message, steps, sorted(set(changed_paths)))
