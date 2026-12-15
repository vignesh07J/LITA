"""Compact, bounded context supplied to the LLM."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent.requirement_parser import RequirementParser
from agent.requirements import ReqKind
from agent.task_state_v3 import TaskState


@dataclass(frozen=True)
class PlannerContext:
    task: str
    project: dict[str, Any]
    tools: list[dict[str, Any]]
    evidence: list[dict[str, Any]]
    changed_paths: list[str]
    validation_required: bool
    requirements: list[dict[str, Any]]
    pending_requirements: list[str]
    conversation_history: list[dict[str, Any]] = field(default_factory=list)
    inspected_files: dict[str, str] = field(default_factory=dict)
    guidance: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "task": self.task,
            "project": self.project,
            "available_tools": self.tools,
            "recent_evidence": self.evidence,
            "changed_paths": self.changed_paths,
            "validation_required": self.validation_required,
            "requirements": self.requirements,
            "pending_requirements": self.pending_requirements,
        }
        if self.inspected_files:
            data["inspected_files"] = self.inspected_files
        if self.guidance:
            data["guidance"] = self.guidance
        if self.conversation_history:
            data["conversation_history"] = self.conversation_history
        return data


class ContextBuilder:
    def build(
        self,
        state: TaskState,
        project: dict[str, Any],
        tools: list[dict[str, Any]],
        conversation_history: list[dict[str, Any]] | None = None,
    ) -> PlannerContext:

        requirements = []
        for item in state.requirements.requirements:
            requirement = {
                "description": item.description,
                "satisfied": item.satisfied,
            }
            if item.kind is not None:
                requirement["kind"] = item.kind.value
            if item.target:
                requirement["target"] = item.target
            if item.expected_symbol:
                requirement["expected_symbol"] = item.expected_symbol
            if item.expected_expression:
                requirement["expected_expression"] = item.expected_expression
            if item.expected_test:
                requirement["expected_test"] = True
            requirements.append(requirement)

        inspected_files: dict[str, str] = {}
        for step in state.steps:
            if step.succeeded and isinstance(step.action.arguments, dict):
                path = step.action.arguments.get("path")
                if not path:
                    continue
                if step.action.tool == "read_file" and step.result.summary:
                    inspected_files[str(path)] = step.result.summary
                elif step.action.tool == "edit_file" and "new_content" in step.action.arguments:
                    inspected_files[str(path)] = str(step.action.arguments["new_content"])
                elif step.action.tool == "create_file" and "content" in step.action.arguments:
                    inspected_files[str(path)] = str(step.action.arguments["content"])

        for cp in state.changed_paths:
            try:
                from security.permissions import safe_path
                p = safe_path(cp)
                if p and p.is_file():
                    inspected_files[str(cp)] = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                pass

        evidence: list[dict[str, Any]] = []
        for step in state.steps[-12:]:
            item: dict[str, Any] = {
                "step_id": step.id,
                "tool": step.action.tool,
                "arguments": step.action.arguments,
                "summary": step.result.summary[-2_000:],
                "success": step.result.success,
                "status": step.status.value,
            }
            if step.action.tool in {"read_file", "edit_file", "create_file"} and step.succeeded:
                path = (step.action.arguments or {}).get("path")
                if path and path in inspected_files:
                    item["file_content"] = inspected_files[path][-4_000:]
                elif step.action.tool == "read_file":
                    item["file_content"] = step.result.summary[-4_000:]
            evidence.append(item)

        guidance_parts: list[str] = []
        if inspected_files:
            file_names = ", ".join(f"'{f}'" for f in sorted(inspected_files.keys()))
            guidance_parts.append(
                f"Files already inspected or modified: {file_names}. Their complete current contents are available in 'inspected_files' and 'recent_evidence'. Do not call read_file on these files again."
            )

        last_step = state.steps[-1] if state.steps else None
        if last_step and (
            last_step.status.value == "repeated_action"
            or "duplicate action blocked" in (last_step.result.summary or "").lower()
        ):
            if last_step.action.tool == "edit_file":
                guidance_parts.append(
                    f"Action blocked: {last_step.result.summary}. Do not repeat the identical edit. "
                    "If the file is already correctly modified, proceed to validate (run tests with run_terminal or propose complete). "
                    "If changes were incomplete, inspect 'inspected_files' and propose a corrective edit with different content."
                )
            else:
                guidance_parts.append(
                    f"Action blocked: {last_step.result.summary}. Do not repeat the same tool call. "
                    "Use the existing evidence to choose the next action."
                )

        if RequirementParser._has_affirmative_edit(
            r"\b(?:create|creating|generate|generating|make|write)\b",
            state.task,
        ):
            targets = [
                requirement.target
                for requirement in state.requirements.requirements
                if requirement.target and requirement.description.endswith(" exists")
            ]
            if targets and any(
                step.succeeded and step.action.tool == "list_files"
                for step in state.steps
            ):
                target_names = ", ".join(f"'{path}'" for path in targets)
                guidance_parts.append(
                    f"A successful list_files result is already available in recent_evidence. "
                    f"Reuse it to check the requested targets {target_names}; do not repeat the listing. "
                    "If any target exists, stop and report it without creating files. "
                    "If none exists, propose create_file for each target; the runtime will require approval before writing."
                )

        pending_mods = [
            req.description[:-len(" is modified")]
            for req in state.requirements.requirements
            if not req.satisfied and req.description.endswith(" is modified")
        ]
        if pending_mods:
            incomplete = [f for f in pending_mods if f in state.changed_paths]
            if incomplete:
                inc_files = ", ".join(f"'{f}'" for f in sorted(incomplete))
                guidance_parts.append(
                    f"File(s) {inc_files} were modified but the requested changes are incomplete. "
                    "Inspect the saved content in 'inspected_files' and propose a corrective edit_file with the missing elements."
                )
            else:
                mod_files = ", ".join(f"'{f}'" for f in sorted(pending_mods))
                guidance_parts.append(
                    f"Pending modifications required: {mod_files}. You must propose edit_file with new_content to apply the requested changes for user approval. Calling list_files or read_file alone does not satisfy a file edit request."
                )
        elif state.changed_paths:
            guidance_parts.append(
                "All requested file modifications have been successfully applied and verified on disk. "
                "Do NOT propose edit_file again. Next, proceed to run tests using run_terminal (e.g. python -m unittest -v <target>) "
                "or propose complete to trigger validation checks."
            )

        pending_outcomes = [
            requirement
            for requirement in state.requirements.requirements
            if not requirement.satisfied
            and requirement.kind is ReqKind.OUTCOME_HOLDS
        ]
        if pending_outcomes:
            targets = ", ".join(
                f"'{requirement.target}'"
                for requirement in pending_outcomes
                if requirement.target
            )
            guidance_parts.append(
                f"Verify the requested outcome in {targets} using successful read_file evidence. "
                "Do not claim it holds based on file existence or an unrelated step."
            )

        if any(
            not requirement.satisfied and requirement.kind is ReqKind.TESTS_PASS
            for requirement in state.requirements.requirements
        ):
            guidance_parts.append(
                "Required tests will be run by the runtime once all other requested outcomes are verified."
            )

        inspection_targets = [
            requirement.target
            for requirement in state.requirements.requirements
            if requirement.kind is ReqKind.INSPECT_FILE and requirement.target
        ]
        inspection_sources = {
            requirement.target
            for requirement in state.requirements.requirements
            if requirement.kind is ReqKind.INSPECT_DISCOVERY and requirement.target
        }
        associated_test_targets = set(inspection_targets) - inspection_sources
        if inspection_sources and not associated_test_targets:
            guidance_parts.append(
                "No conventionally associated test file was discovered. State that fact in Missing Test Coverage; do not imply an absent test file was inspected."
            )
        if any(
            not requirement.satisfied
            and requirement.kind is ReqKind.INSPECT_DISCOVERY
            for requirement in state.requirements.requirements
        ):
            guidance_parts.append(
                "For each inspection target, use retrieve_relevant_code or list_files on that target's exact parent directory to discover associated tests. Read every discovered associated test file with read_file; paths must match the target's relative path rather than only its basename."
            )
        if any(
            not requirement.satisfied
            and requirement.kind is ReqKind.INSPECT_FILE
            for requirement in state.requirements.requirements
        ):
            targets = ", ".join(f"'{path}'" for path in inspection_targets)
            guidance_parts.append(
                f"Read each required inspection file with read_file before reporting conclusions: {targets}."
            )
        if any(
            not requirement.satisfied
            and requirement.kind is ReqKind.INSPECTION_REPORT
            for requirement in state.requirements.requirements
        ):
            guidance_parts.append(
                "Do not complete with a file-existence summary. Provide a substantive report with these separate sections: Files Inspected, Behaviors Examined, Confirmed Bugs (or explicitly none), Potential Risks, Missing Test Coverage, and Recommendations. Ground it in the successful read_file evidence, distinguish bugs from coverage gaps, and do not propose workspace edits."
            )

        guidance = " ".join(guidance_parts) if guidance_parts else None

        return PlannerContext(
            task=state.task,
            project=project,
            tools=tools,
            evidence=evidence,
            changed_paths=sorted(state.changed_paths)[:24],
            validation_required=state.validation_required,
            requirements=requirements,
            pending_requirements=state.pending_requirements(),
            conversation_history=conversation_history or [],
            inspected_files=inspected_files,
            guidance=guidance,
        )