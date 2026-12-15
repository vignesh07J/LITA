from __future__ import annotations

import re
from pathlib import Path

from agent.requirements import ReqKind, RequirementSet
from security.permissions import WORKSPACE


class RequirementParser:
    """
    Extracts simple, concrete task requirements from
    natural-language user requests.
    """

    FILE_PATTERN = re.compile(
        r"\b(?:[A-Za-z]:)?[\w./\\-]+\.(?:py|js|ts|tsx|jsx|json|md|txt|csv|html|css)\b",
        re.IGNORECASE,
    )

    _EDIT_FILE_PATTERN = re.compile(
        r"\b(?:edit|modify|update|change|fix|patch|refactor)\s+(?:the\s+)?(?:existing\s+)?(?:file\s+)?([`'\"]?)([\w./\\-]+\.\w+)\1\b",
        re.IGNORECASE,
    )

    _ADD_TO_FILE_PATTERN = re.compile(
        r"\b(?:add|insert|append)\s+.+?\s+(?:to|in|into)\s+(?:the\s+)?(?:existing\s+)?(?:file\s+)?([`'\"]?)([\w./\\-]+\.\w+)\1\b",
        re.IGNORECASE,
    )

    _IN_FILE_ACTION_PATTERN = re.compile(
        r"\b(?:in|inside)\s+(?:the\s+)?(?:existing\s+)?(?:file\s+)?([`'\"]?)([\w./\\-]+\.\w+)\1\s*,\s*(?:add|edit|modify|update|change|implement|fix|refactor)\b",
        re.IGNORECASE,
    )

    _NON_AFFIRMATIVE_EDIT_PREFIX_PATTERN = re.compile(
        r"\b(?:do\s+not|don't|dont|never|without|if|unless|when|only\s+if|in\s+case)\b",
        re.IGNORECASE,
    )

    _CONTRASTING_CLAUSE_PATTERN = re.compile(
        r"\b(?:but|however|instead|otherwise|else)\b",
        re.IGNORECASE,
    )

    _POSTFIX_CONDITIONAL_PATTERN = re.compile(
        r"\s*,?\s*(?:only\s+)?(?:if|unless|when)\b",
        re.IGNORECASE,
    )

    _CREATE_FILE_PATTERN = re.compile(
        r"\b(?:create|generate|make|write)\s+(?:a\s+)?(?:new\s+)?(?:file\s+)?([`'\"]?)([\w./\\-]+\.\w+)\1\b",
        re.IGNORECASE,
    )

    _TEST_EXECUTION_PATTERN = re.compile(
        r"\b(?:(?:re)?run|execute)\s+(?:the\s+)?"
        r"(?:project\s+|unit\s+)?(?:tests?|test\s+suite)\b"
        r"|\bverify\s+(?:that\s+)?(?:the\s+)?"
        r"(?:project\s+|unit\s+)?tests?\s+(?:pass|succeed)\b"
        r"|\bverify\s+(?:the\s+)?(?:project\s+|unit\s+)?"
        r"(?:tests?|test\s+suite)\b"
        r"(?!\s+(?:exist|exists|are\s+present|is\s+present))",
        re.IGNORECASE,
    )

    _NEGATED_TEST_PATTERN = re.compile(
        r"\b(?:without|do\s+not|don't|dont)\s+(?:(?:re)?running|(?:re)?run|executing|execute)\s+(?:the\s+)?(?:project\s+|unit\s+)?tests?\b",
        re.IGNORECASE,
    )

    _VALIDATION_EXECUTION_PATTERN = re.compile(
        r"\b(?:run|execute|perform|verify)\s+"
        r"(?:the\s+)?validation\b",
        re.IGNORECASE,
    )

    _FUNCTION_OUTCOME_PATTERN = re.compile(
        r"\b(?:ensure|verify|check|make\s+sure)\s+(?:that\s+)?"
        r"(?:the\s+)?(?:function\s+)?[`'\"]?"
        r"(?P<symbol>[A-Za-z_]\w*)(?:\s*\([^)]*\))?[`'\"]?\s+returns?\s+"
        r"(?P<expression>`[^`]+`|.+?)"
        r"(?=\s+(?:in|inside)\s+(?:the\s+)?(?:file\s+)?"
        r"[\w./\\-]+\.\w+|\s+and\s+(?:that\s+)?(?:its|the)\s+"
        r"(?:unit\s+)?tests?\b|[,;.!?]|$)",
        re.IGNORECASE,
    )

    _MODIFICATION_FUNCTION_OUTCOME_PATTERN = re.compile(
        r"\b(?:add(?:ing)?|create|creating|implement(?:ing)?|define|defining)\s+"
        r"(?:a\s+)?(?:new\s+)?(?:function\s+)?(?:named\s+|called\s+)?"
        r"[`'\"]?(?P<symbol>[A-Za-z_]\w*)[`'\"]?\s*"
        r"(?:\([^)]*\))?[^.!?;\n]*?\breturns?\s+"
        r"(?P<expression>[^,.!?;\n]+)",
        re.IGNORECASE,
    )

    _OUTCOME_VERB_PATTERN = re.compile(
        r"\b(?:ensure|verify|check|make\s+sure)\b",
        re.IGNORECASE,
    )

    _ADD_TEST_PATTERN = re.compile(
        r"\b(?:add(?:ing)?\s+(?:a\s+)?(?:unit\s+)?test|and\s+(?:a\s+)?(?:unit\s+)?test)\b",
        re.IGNORECASE,
    )

    _TEST_EXISTENCE_PATTERN = re.compile(
        r"\b(?:unit\s+)?tests?\s+(?:exist|exists|are\s+present|is\s+present|"
        r"are\s+included|is\s+included)\b",
        re.IGNORECASE,
    )

    _NAMED_FUNCTION_PATTERN = re.compile(
        r"\b(?:function|method)\s+(?:named\s+|called\s+)?[`'\"]?([A-Za-z_]\w*)[`'\"]?"
        r"|\b([A-Za-z_]\w*)\s+(?:function|method)\b"
        r"|\b[`'\"]?([A-Za-z_]\w*)[`'\"]?\s*\([^)]*\)[`'\"]?",
        re.IGNORECASE,
    )

    _NON_SYMBOL_WORDS = frozenset(
        {"a", "an", "and", "or", "the", "tests", "test", "exists", "exist"}
    )

    @staticmethod
    def normalize_file_path(filename: str) -> str:
        filename = filename.strip("`'\"")
        normalized = filename.replace("\\", "/")
        path = Path(filename)
        candidate = path if path.is_absolute() else WORKSPACE / normalized
        resolved = candidate.resolve()
        try:
            return resolved.relative_to(WORKSPACE.resolve()).as_posix()
        except ValueError:
            return Path(normalized).as_posix()

    @classmethod
    def _has_affirmative_edit(
        cls,
        pattern: str,
        task: str,
    ) -> bool:
        for match in re.finditer(pattern, task, re.IGNORECASE):
            clause_start = max(
                task.rfind(delimiter, 0, match.start())
                for delimiter in (".", "!", "?", ";", "\n")
            )
            prefix = task[clause_start + 1:match.start()]
            contrasts = list(cls._CONTRASTING_CLAUSE_PATTERN.finditer(prefix))
            if contrasts:
                prefix = prefix[contrasts[-1].end():]

            suffix = task[match.end():]
            if (
                cls._NON_AFFIRMATIVE_EDIT_PREFIX_PATTERN.search(prefix)
                or cls._POSTFIX_CONDITIONAL_PATTERN.match(suffix)
            ):
                continue
            return True
        return False

    @classmethod
    def _expected_function_symbol(cls, task: str) -> str | None:
        for match in cls._NAMED_FUNCTION_PATTERN.finditer(task):
            symbol = next((group for group in match.groups() if group), None)
            if symbol and symbol.casefold() not in cls._NON_SYMBOL_WORDS:
                return symbol
        return None

    def parse(
        self,
        task: str,
    ) -> RequirementSet:

        requirements = RequirementSet()
        files = self.FILE_PATTERN.findall(task)
        task_lower = task.lower()
        seen = set()

        for filename in files:
            normalized = self.normalize_file_path(filename)

            if normalized in seen:
                continue

            seen.add(normalized)

            raw_base = normalized.rsplit("/", 1)[-1]
            escaped_base = re.escape(raw_base)

            # Determine whether this specific file is targeted for edit vs create
            is_edit_target = bool(
                self._has_affirmative_edit(
                    rf"\b(?:edit|modify|update|change|fix|patch|refactor)\s+(?:the\s+)?(?:existing\s+)?(?:file\s+)?(?:[`'\"]?){escaped_base}(?:[`'\"]?)\b",
                    task,
                )
                or self._has_affirmative_edit(
                    rf"\b(?:add|insert|append)\s+.+?\s+(?:to|in|into)\s+(?:the\s+)?(?:existing\s+)?(?:file\s+)?(?:[`'\"]?){escaped_base}(?:[`'\"]?)\b",
                    task,
                )
                or self._has_affirmative_edit(
                    rf"\b(?:in|inside)\s+(?:the\s+)?(?:existing\s+)?(?:file\s+)?(?:[`'\"]?){escaped_base}(?:[`'\"]?)\s*,\s*(?:add|edit|modify|update|change|implement|fix|refactor)\b",
                    task,
                )
            )

            if is_edit_target:
                requirements.add(
                    f"{normalized} is modified",
                    kind=ReqKind.MUST_CHANGE,
                    target=normalized,
                )
            else:
                requirements.add(
                    f"{normalized} exists",
                    target=normalized,
                )

        modification_outcome = self._MODIFICATION_FUNCTION_OUTCOME_PATTERN.search(task)
        modification_requirements = [
            requirement
            for requirement in requirements.requirements
            if requirement.kind is ReqKind.MUST_CHANGE
        ]
        if modification_outcome and len(modification_requirements) == 1:
            requirement = modification_requirements[0]
            requirement.expected_symbol = modification_outcome.group("symbol")
            requirement.expected_expression = modification_outcome.group(
                "expression"
            ).strip().strip("`'\" ")
            requirement.expected_test = bool(
                self._ADD_TEST_PATTERN.search(task)
                and not self._TEST_EXISTENCE_PATTERN.search(task)
            )

        has_requested_tests = (
            self._TEST_EXECUTION_PATTERN.search(task)
            or (
                self._ADD_TEST_PATTERN.search(task)
                and not self._TEST_EXISTENCE_PATTERN.search(task)
            )
        )
        if has_requested_tests and not self._NEGATED_TEST_PATTERN.search(task):
            requirements.add(
                "tests pass",
                kind=ReqKind.TESTS_PASS,
            )

        outcome = self._FUNCTION_OUTCOME_PATTERN.search(task)
        if outcome:
            target_match = next(
                (
                    file_path
                    for file_path in files
                    if file_path.casefold() in task[outcome.end():].casefold()
                    or file_path.casefold() in task[:outcome.start()].casefold()
                ),
                None,
            )
            if target_match:
                normalized_target = self.normalize_file_path(target_match)
                requirements.add(
                    f"{normalized_target} outcome holds",
                    kind=ReqKind.OUTCOME_HOLDS,
                    target=normalized_target,
                    expected_symbol=outcome.group("symbol"),
                    expected_expression=outcome.group("expression").strip().strip("`'\" ").rstrip("."),
                    expected_test=bool(self._TEST_EXISTENCE_PATTERN.search(task)),
                )
        elif self._OUTCOME_VERB_PATTERN.search(task):
            expected_symbol = self._expected_function_symbol(task)
            target_match = next(
                (
                    file_path
                    for file_path in files
                    if file_path.casefold() in task.casefold()
                ),
                None,
            )
            if target_match and expected_symbol and not any(
                requirement.kind is ReqKind.MUST_CHANGE
                and requirement.target == self.normalize_file_path(target_match)
                for requirement in requirements.requirements
            ):
                normalized_target = self.normalize_file_path(target_match)
                requirements.add(
                    f"{normalized_target} outcome holds",
                    kind=ReqKind.OUTCOME_HOLDS,
                    target=normalized_target,
                    expected_symbol=expected_symbol,
                    expected_test=bool(self._TEST_EXISTENCE_PATTERN.search(task)),
                )

        outcome_targets = {
            requirement.target
            for requirement in requirements.requirements
            if requirement.kind is ReqKind.OUTCOME_HOLDS and requirement.target
        }
        if outcome_targets:
            requirements.requirements[:] = [
                requirement
                for requirement in requirements.requirements
                if not (
                    requirement.kind is None
                    and requirement.description.endswith(" exists")
                    and requirement.description[:-len(" exists")] in outcome_targets
                )
            ]

        if self._VALIDATION_EXECUTION_PATTERN.search(task):
            requirements.add(
                "validation passes"
            )

        if (
            "documentation" in task_lower
            or "document" in task_lower
            or "readme" in task_lower
        ):
            requirements.add(
                "documentation is complete"
            )

        if re.search(
            r"\b(?:ask\s+for\s+approval|require\s+approval|approval\s+before\s+(?:writing|modifying|creating|deleting)|request\s+approval)\b",
            task_lower,
        ):
            requirements.add("approval granted before mutation")

        return requirements
