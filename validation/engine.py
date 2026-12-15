"""Validation planning and execution; command checks use the registered safe terminal."""

from __future__ import annotations

import ast
import json
import py_compile
import re
import subprocess
from typing import Callable
from pathlib import Path

from agent.contracts import ToolResult
from agent.registry import ToolRegistry
from project.discovery import ProjectDiscovery, ProjectProfile
from security.permissions import safe_path
from validation.models import (
    ValidationCheck,
    ValidationKind,
    ValidationPlan,
    ValidationReport,
    ValidationResult,
)


class ValidationEngine:
    def __init__(
        self,
        discovery: ProjectDiscovery | None = None,
    ) -> None:
        self.discovery = discovery or ProjectDiscovery()

    def plan(
        self,
        changed_paths: list[str],
        profile: ProjectProfile | None = None,
        test_targets: list[str] | None = None,
    ) -> ValidationPlan:
        profile = profile or self.discovery.discover()
        checks: list[ValidationCheck] = []

        for path in sorted(set(changed_paths)):
            suffix = Path(path).suffix.lower()

            if suffix == ".py":
                checks.append(
                    ValidationCheck(
                        ValidationKind.PYTHON_COMPILE,
                        f"Compile {path}",
                        path=path,
                    )
                )

            elif suffix == ".json":
                checks.append(
                    ValidationCheck(
                        ValidationKind.JSON_PARSE,
                        f"Parse {path}",
                        path=path,
                    )
                )

            elif suffix in {".md", ".markdown"}:
                checks.append(
                    ValidationCheck(
                        ValidationKind.MARKDOWN,
                        f"Read Markdown {path}",
                        path=path,
                    )
                )

            elif suffix in {
                ".txt",
                ".rst",
                ".toml",
                ".yaml",
                ".yml",
            }:
                checks.append(
                    ValidationCheck(
                        ValidationKind.TEXT_UTF8,
                        f"Read text {path}",
                        path=path,
                    )
                )

        targets: list[str] = []
        for t in (test_targets or []):
            if t:
                norm_t = t.replace("\\", "/").strip()
                if norm_t not in targets:
                    targets.append(norm_t)

        # Also inspect changed_paths: any changed Python file that contains tests
        # must have its tests run as a scoped test target.
        for path in changed_paths:
            normalized_p = path.replace("\\", "/").strip()
            if normalized_p.lower().endswith(".py") and normalized_p not in targets:
                if self._python_target_has_tests(normalized_p):
                    targets.append(normalized_p)

        valid_targets: list[str] = []
        for target in sorted(set(targets)):
            if target.lower().endswith(".py") and not self._python_target_has_tests(target):
                continue
            valid_targets.append(target)

        if valid_targets:
            for target in valid_targets:
                struct = self._detect_python_test_structure(target)
                if "pytest" in profile.test_frameworks:
                    command = (
                        "python",
                        "-m",
                        "pytest",
                        "-v",
                        target,
                    )
                elif struct.get("has_unittest_classes") or struct.get("has_unittest_main"):
                    module_name = self._test_module_name(target)
                    command = (
                        "python",
                        "-m",
                        "unittest",
                        "-v",
                        module_name,
                    )
                elif struct.get("has_main") and struct.get("has_test_functions"):
                    # Standalone test script with top-level test functions and __main__ block
                    command = (
                        "python",
                        target,
                    )
                else:
                    module_name = self._test_module_name(target)
                    command = (
                        "python",
                        "-m",
                        "unittest",
                        "-v",
                        module_name,
                    )

                checks.append(
                    ValidationCheck(
                        kind=ValidationKind.PROJECT_TEST,
                        label=f"Run requested test: {target}",
                        command=command,
                        target=target,
                    )
                )
        else:
            # No requested target or changed test file, so fall back to the
            # project's configured test command(s).
            checks.extend(
                ValidationCheck(
                    ValidationKind.PROJECT_TEST,
                    "Run project tests",
                    command=tuple(command),
                )
                for command in profile.test_commands
            )

        checks.extend(
            ValidationCheck(
                ValidationKind.PROJECT_BUILD,
                "Run project build",
                command=tuple(command),
                required=False,
            )
            for command in profile.build_commands
        )

        return ValidationPlan(tuple(checks))

    def execute(
        self,
        plan: ValidationPlan,
        registry: ToolRegistry,
        cancel_requested: Callable[[], bool] | None = None,
    ) -> ValidationReport:
        results: list[ValidationResult] = []

        for check in plan.checks:
            if cancel_requested is not None and cancel_requested():
                break

            if check.command:
                result = registry.execute(
                    "run_terminal",
                    {
                        "command": subprocess.list2cmdline(
                            list(check.command)
                        )
                    },
                )

                if (
                    check.kind is ValidationKind.PROJECT_TEST
                    and check.target is not None
                ):
                    if self._is_pytest_command(check.command):
                        result = self._verify_scoped_pytest_result(
                            result,
                            check.target,
                        )
                    elif self._is_unittest_command(check.command):
                        result = self._verify_scoped_unittest_result(
                            result,
                            check.target,
                        )
                    else:
                        result = self._verify_scoped_script_result(
                            result,
                            check.target,
                        )
                elif check.kind is ValidationKind.PROJECT_TEST and check.target is None:
                    exit_code = result.data.get("exit_code") if isinstance(result.data, dict) else None
                    if exit_code is None:
                        m = re.search(r"exit code:\s*(-?\d+)", result.summary, re.IGNORECASE)
                        exit_code = int(m.group(1)) if m else (0 if result.success else 1)
                    match = re.search(r"\bRan\s+(\d+)\s+tests?\b", result.summary, re.IGNORECASE)
                    test_count = int(match.group(1)) if match else 0
                    result = ToolResult(
                        result.success,
                        result.summary,
                        error_code=result.error_code,
                        data={
                            "target": "project",
                            "tests_run": test_count,
                            "exit_code": exit_code,
                            "result": "PASSED" if result.success else "FAILED",
                        },
                        validation_performed=True,
                    )

            elif check.kind is ValidationKind.PYTHON_COMPILE:
                result = self._compile_python(
                    check.path or ""
                )

            elif check.kind is ValidationKind.JSON_PARSE:
                result = self._parse_json(
                    check.path or ""
                )

            else:
                result = self._read_utf8(
                    check.path or "",
                    markdown=check.kind is ValidationKind.MARKDOWN,
                )

            results.append(
                ValidationResult(
                    check,
                    result,
                )
            )

            # If a local compilation, parse, or read check fails, stop early
            # so broken code is not submitted to terminal commands.
            if not result.success and check.command is None:
                break

        return ValidationReport(results)

    def validate_files(
        self,
        changed_paths: list[str],
    ) -> list[ToolResult]:
        """Legacy-compatible local-only validation helper; V3 uses plan()+execute()."""
        return [
            item.result
            for item in self.execute_local(
                self.plan(changed_paths)
            ).results
        ]

    def execute_local(
        self,
        plan: ValidationPlan,
    ) -> ValidationReport:
        results: list[ValidationResult] = []

        for check in plan.checks:
            if check.command:
                continue

            if check.kind is ValidationKind.PYTHON_COMPILE:
                result = self._compile_python(
                    check.path or ""
                )

            elif check.kind is ValidationKind.JSON_PARSE:
                result = self._parse_json(
                    check.path or ""
                )

            else:
                result = self._read_utf8(
                    check.path or "",
                    markdown=check.kind is ValidationKind.MARKDOWN,
                )

            results.append(
                ValidationResult(
                    check,
                    result,
                )
            )

        return ValidationReport(results)

    def project_commands(
        self,
    ) -> tuple[ProjectProfile, list[list[str]]]:
        profile = self.discovery.discover()

        return (
            profile,
            profile.test_commands + profile.build_commands,
        )

    @staticmethod
    def _detect_python_test_structure(
        target: str,
    ) -> dict[str, bool]:
        """Detect test functions, unittest classes, and main entry points in a Python file."""
        try:
            source_path = safe_path(target)
            source = source_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(source_path))
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
            return {
                "has_tests": False,
                "has_unittest_classes": False,
                "has_test_functions": False,
                "has_main": False,
                "has_unittest_main": False,
            }

        has_unittest_classes = False
        has_test_functions = False
        has_main = False
        has_unittest_main = False

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                has_test_functions = True

            if isinstance(node, ast.ClassDef):
                is_tc = any(
                    (isinstance(base, ast.Name) and base.id in {"TestCase", "SimpleTestCase", "TransactionTestCase"})
                    or (isinstance(base, ast.Attribute) and base.attr == "TestCase")
                    for base in node.bases
                )
                has_test_method = any(
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and member.name.startswith("test_")
                    for member in node.body
                )
                if is_tc or has_test_method:
                    has_unittest_classes = True

            if isinstance(node, ast.If):
                if isinstance(node.test, ast.Compare) and len(node.test.comparators) == 1:
                    left = node.test.left
                    right = node.test.comparators[0]
                    if (
                        isinstance(left, ast.Name)
                        and left.id == "__name__"
                        and isinstance(right, ast.Constant)
                        and right.value == "__main__"
                    ):
                        has_main = True
                        for child in ast.walk(node):
                            if isinstance(child, ast.Call):
                                if (isinstance(child.func, ast.Attribute) and child.func.attr == "main") or (
                                    isinstance(child.func, ast.Name) and child.func.id == "main"
                                ):
                                    has_unittest_main = True

        has_tests = has_unittest_classes or has_test_functions
        return {
            "has_tests": has_tests,
            "has_unittest_classes": has_unittest_classes,
            "has_test_functions": has_test_functions,
            "has_main": has_main,
            "has_unittest_main": has_unittest_main,
        }

    @staticmethod
    def _python_target_has_tests(
        target: str,
    ) -> bool:
        """Return True when a Python file contains recognizable tests."""
        return ValidationEngine._detect_python_test_structure(target)["has_tests"]

    @staticmethod
    def _test_module_name(
        target: str,
    ) -> str:
        normalized = target.replace("\\", "/").strip()
        if normalized.startswith("./"):
            normalized = normalized[2:]
        if normalized.lower().startswith("workspace/"):
            normalized = normalized[len("workspace/"):]

        if normalized.lower().endswith(".py"):
            normalized = normalized[:-3]

        return normalized.replace("/", ".")

    @staticmethod
    def _is_pytest_command(
        command: tuple[str, ...],
    ) -> bool:
        return (
            len(command) >= 4
            and command[0].lower() == "python"
            and command[1] == "-m"
            and command[2].lower() == "pytest"
        )

    @staticmethod
    def _is_unittest_command(
        command: tuple[str, ...],
    ) -> bool:
        return (
            len(command) >= 4
            and command[0].lower() == "python"
            and command[1] == "-m"
            and command[2].lower() == "unittest"
        )

    @staticmethod
    def _verify_scoped_unittest_result(
        result: ToolResult,
        target: str,
    ) -> ToolResult:
        exit_code = result.data.get("exit_code") if isinstance(result.data, dict) else None
        if exit_code is None:
            m = re.search(r"exit code:\s*(-?\d+)", result.summary, re.IGNORECASE)
            exit_code = int(m.group(1)) if m else (0 if result.success else 1)

        output = " ".join(
            [
                str(result.data.get("stdout", "") if isinstance(result.data, dict) else ""),
                str(result.data.get("stderr", "") if isinstance(result.data, dict) else ""),
                result.summary,
            ]
        )

        match = re.search(
            r"\bRan\s+(\d+)\s+tests?\b",
            output,
            flags=re.IGNORECASE,
        )
        test_count = int(match.group(1)) if match else 0

        if not result.success:
            return ToolResult(
                False,
                (
                    f"Scoped unittest failed for {target}: "
                    f"{test_count} test(s) executed (exit code: {exit_code}). "
                    f"Result: FAILED.\n{result.summary}"
                ),
                error_code=result.error_code or "scoped_unittest_failed",
                data={
                    "target": target,
                    "tests_run": test_count,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        if not match:
            return ToolResult(
                False,
                (
                    f"Scoped test verification failed for {target}: "
                    f"unittest output did not contain a test count (exit code: {exit_code}). "
                    f"Result: FAILED."
                ),
                error_code="scoped_test_count_missing",
                data={
                    "target": target,
                    "tests_run": 0,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        if test_count < 1:
            return ToolResult(
                False,
                (
                    f"Scoped test verification failed for {target}: "
                    f"0 tests were executed (exit code: {exit_code}). "
                    f"Result: FAILED."
                ),
                error_code="scoped_test_zero_tests",
                data={
                    "target": target,
                    "tests_run": 0,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        return ToolResult(
            True,
            (
                f"Scoped unittest passed for {target}: "
                f"{test_count} test(s) executed (exit code: {exit_code}). "
                f"Result: PASSED."
            ),
            data={
                "target": target,
                "tests_run": test_count,
                "exit_code": exit_code,
                "result": "PASSED",
            },
            validation_performed=True,
        )

    @staticmethod
    def _verify_scoped_pytest_result(
        result: ToolResult,
        target: str,
    ) -> ToolResult:
        exit_code = result.data.get("exit_code") if isinstance(result.data, dict) else None
        if exit_code is None:
            m = re.search(r"exit code:\s*(-?\d+)", result.summary, re.IGNORECASE)
            exit_code = int(m.group(1)) if m else (0 if result.success else 1)

        output = " ".join(
            [
                str(result.data.get("stdout", "") if isinstance(result.data, dict) else ""),
                str(result.data.get("stderr", "") if isinstance(result.data, dict) else ""),
                result.summary,
            ]
        )

        match = re.search(
            r"\b(\d+)\s+passed\b",
            output,
            flags=re.IGNORECASE,
        )
        passed_count = int(match.group(1)) if match else 0

        if not result.success:
            return ToolResult(
                False,
                (
                    f"Scoped pytest failed for {target}: "
                    f"{passed_count} test(s) passed (exit code: {exit_code}). "
                    f"Result: FAILED.\n{result.summary}"
                ),
                error_code=result.error_code or "scoped_pytest_failed",
                data={
                    "target": target,
                    "tests_run": passed_count,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        if not match:
            return ToolResult(
                False,
                (
                    f"Scoped test verification failed for {target}: "
                    f"pytest output did not contain a passed-test count (exit code: {exit_code}). "
                    f"Result: FAILED."
                ),
                error_code="scoped_pytest_count_missing",
                data={
                    "target": target,
                    "tests_run": 0,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        if passed_count < 1:
            return ToolResult(
                False,
                (
                    f"Scoped test verification failed for {target}: "
                    f"0 tests passed (exit code: {exit_code}). "
                    f"Result: FAILED."
                ),
                error_code="scoped_pytest_zero_passed",
                data={
                    "target": target,
                    "tests_run": 0,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        return ToolResult(
            True,
            (
                f"Scoped pytest passed for {target}: "
                f"{passed_count} test(s) passed (exit code: {exit_code}). "
                f"Result: PASSED."
            ),
            data={
                "target": target,
                "tests_run": passed_count,
                "exit_code": exit_code,
                "result": "PASSED",
            },
            validation_performed=True,
        )

    @staticmethod
    def _verify_scoped_script_result(
        result: ToolResult,
        target: str,
    ) -> ToolResult:
        exit_code = result.data.get("exit_code") if isinstance(result.data, dict) else None
        if exit_code is None:
            m = re.search(r"exit code:\s*(-?\d+)", result.summary, re.IGNORECASE)
            exit_code = int(m.group(1)) if m else (0 if result.success else 1)

        if not result.success or exit_code != 0:
            return ToolResult(
                False,
                (
                    f"Scoped test script failed for {target}: "
                    f"exit code: {exit_code}. Result: FAILED.\n{result.summary}"
                ),
                error_code=result.error_code or "scoped_script_failed",
                data={
                    "target": target,
                    "tests_run": 0,
                    "exit_code": exit_code,
                    "result": "FAILED",
                },
                validation_performed=True,
            )

        output = " ".join(
            [
                str(result.data.get("stdout", "") if isinstance(result.data, dict) else ""),
                str(result.data.get("stderr", "") if isinstance(result.data, dict) else ""),
                result.summary,
            ]
        )
        return ToolResult(
            True,
            (
                f"Scoped standalone test script passed for {target}: "
                f"exit code: {exit_code}. Result: PASSED."
            ),
            data={
                "target": target,
                "tests_run": 1,
                "exit_code": exit_code,
                "result": "PASSED",
                "output": output[:500],
            },
            validation_performed=True,
        )

    @staticmethod
    def _check_python_imports(
        source: str,
        path: str,
    ) -> ToolResult | None:
        """Statically verify that referenced test frameworks and base classes are imported."""
        try:
            tree = ast.parse(source, filename=path)
        except Exception:
            # Syntax errors are caught by py_compile
            return None

        imported_modules: set[str] = set()
        imported_names: set[str] = set()

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_modules.add(node.module.split(".")[0])
                for alias in node.names:
                    imported_names.add(alias.asname or alias.name)

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for base in node.bases:
                    if isinstance(base, ast.Attribute) and isinstance(base.value, ast.Name):
                        mod_name = base.value.id
                        if mod_name == "unittest" and "unittest" not in imported_modules:
                            return ToolResult(
                                False,
                                f"Python validation failed for {path}: Class '{node.name}' references "
                                f"unittest.{base.attr}, but 'unittest' is not imported. Add 'import unittest' to {path}.",
                                error_code="python_compile_failed",
                                validation_performed=True,
                            )
                        elif mod_name == "pytest" and "pytest" not in imported_modules:
                            return ToolResult(
                                False,
                                f"Python validation failed for {path}: Class '{node.name}' references "
                                f"pytest.{base.attr}, but 'pytest' is not imported. Add 'import pytest' to {path}.",
                                error_code="python_compile_failed",
                                validation_performed=True,
                            )
                    elif isinstance(base, ast.Name):
                        if base.id in {"TestCase", "SimpleTestCase", "TransactionTestCase"} and base.id not in imported_names:
                            return ToolResult(
                                False,
                                f"Python validation failed for {path}: Class '{node.name}' references "
                                f"{base.id}, but '{base.id}' is not imported. Add 'from unittest import {base.id}' to {path}.",
                                error_code="python_compile_failed",
                                validation_performed=True,
                            )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    if node.func.value.id == "unittest" and "unittest" not in imported_modules:
                        return ToolResult(
                            False,
                            f"Python validation failed for {path}: Call to unittest.{node.func.attr}() found, "
                            f"but 'unittest' is not imported. Add 'import unittest' to {path}.",
                            error_code="python_compile_failed",
                            validation_performed=True,
                        )

        return None

    @staticmethod
    def _compile_python(
        path: str,
    ) -> ToolResult:
        try:
            target_file = safe_path(path)
            py_compile.compile(
                str(target_file),
                doraise=True,
            )

        except (
            OSError,
            py_compile.PyCompileError,
        ) as error:
            return ToolResult(
                False,
                (
                    f"Python compilation failed for "
                    f"{path}: {error}"
                ),
                error_code="python_compile_failed",
                validation_performed=True,
            )

        try:
            source = target_file.read_text(encoding="utf-8")
            import_error = ValidationEngine._check_python_imports(source, path)
            if import_error is not None:
                return import_error
        except (OSError, UnicodeDecodeError):
            pass

        return ToolResult(
            True,
            f"Python compilation passed: {path}",
            validation_performed=True,
        )

    @staticmethod
    def _parse_json(
        path: str,
    ) -> ToolResult:
        try:
            with safe_path(path).open(
                encoding="utf-8"
            ) as source:
                json.load(source)

        except (
            OSError,
            json.JSONDecodeError,
        ) as error:
            return ToolResult(
                False,
                (
                    f"JSON validation failed for "
                    f"{path}: {error}"
                ),
                error_code="json_parse_failed",
                validation_performed=True,
            )

        return ToolResult(
            True,
            f"JSON validation passed: {path}",
            validation_performed=True,
        )

    @staticmethod
    def _read_utf8(
        path: str,
        markdown: bool = False,
    ) -> ToolResult:
        try:
            safe_path(path).read_text(
                encoding="utf-8"
            )

        except (
            OSError,
            UnicodeDecodeError,
        ) as error:
            return ToolResult(
                False,
                (
                    f"Text validation failed for "
                    f"{path}: {error}"
                ),
                error_code="text_read_failed",
                validation_performed=True,
            )

        label = (
            "Markdown"
            if markdown
            else "UTF-8 text"
        )

        return ToolResult(
            True,
            f"{label} validation passed: {path}",
            validation_performed=True,
        )
