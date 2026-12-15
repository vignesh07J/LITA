"""Compact, extensible workspace discovery for Runtime V3."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from security.permissions import WORKSPACE


_IGNORED = {
    ".git",
    ".venv",
    "__pycache__",
    ".lita_backups",
    "node_modules",
}


@dataclass
class ProjectProfile:
    root: Path
    languages: set[str] = field(default_factory=set)
    package_managers: set[str] = field(default_factory=set)
    test_frameworks: set[str] = field(default_factory=set)
    test_commands: list[list[str]] = field(default_factory=list)
    build_commands: list[list[str]] = field(default_factory=list)
    entry_points: list[str] = field(default_factory=list)
    configuration_files: list[str] = field(default_factory=list)
    relevant_files: list[str] = field(default_factory=list)
    is_git_repository: bool = False

    def summary(self) -> str:
        return (
            f"languages={', '.join(sorted(self.languages)) or 'unknown'}; "
            f"package_managers={', '.join(sorted(self.package_managers)) or 'none'}; "
            f"tests={', '.join(sorted(self.test_frameworks)) or 'none'}; "
            f"builds={len(self.build_commands)}; "
            f"git={self.is_git_repository}"
        )

    def planner_context(self, limit: int = 40) -> dict:
        return {
            "languages": sorted(self.languages),
            "package_managers": sorted(self.package_managers),
            "test_frameworks": sorted(self.test_frameworks),
            "entry_points": self.entry_points[:limit],
            "configuration_files": self.configuration_files[:limit],
            "relevant_files": self.relevant_files[:limit],
            "is_git_repository": self.is_git_repository,
            "test_commands": self.test_commands[:4],
            "build_commands": self.build_commands[:4],
        }


class ProjectDetector:
    def detect(
        self,
        root: Path,
        profile: ProjectProfile,
    ) -> None:
        raise NotImplementedError


class PythonDetector(ProjectDetector):
    def detect(
        self,
        root: Path,
        profile: ProjectProfile,
    ) -> None:
        files = list(root.glob("*.py"))

        markers = [
            item
            for item in (
                "pyproject.toml",
                "requirements.txt",
                "setup.py",
                "setup.cfg",
                "pytest.ini",
                "tox.ini",
            )
            if (root / item).is_file()
        ]

        if not files and not markers:
            return

        profile.languages.add("python")
        profile.configuration_files.extend(markers)

        tests = (
            list(root.glob("test*.py"))
            + list(root.glob("*_test.py"))
        )

        if (
            (root / "pytest.ini").is_file()
            or any(
                "pytest"
                in item.read_text(
                    encoding="utf-8",
                    errors="ignore",
                ).lower()
                for item in [
                    root / "pyproject.toml"
                ]
                if item.is_file()
            )
        ):
            profile.test_frameworks.add("pytest")
            profile.test_commands.append(
                [
                    "python",
                    "-m",
                    "pytest",
                    "-q",
                ]
            )

        elif tests:
            profile.test_frameworks.add("unittest")
            profile.test_commands.append(
                [
                    "python",
                    "-m",
                    "unittest",
                    "discover",
                    "-v",
                ]
            )

        entry_candidates = {
            "main.py",
            "app.py",
            "manage.py",
            "run.py",
            "server.py",
            "cli.py",
        }
        for item in files:
            if item.name in entry_candidates:
                profile.entry_points.append(item.name)
            elif (
                item.name.endswith(".py")
                and not item.name.startswith("test_")
                and not item.name.endswith("_test.py")
            ):
                try:
                    content = item.read_text(encoding="utf-8", errors="ignore")
                    if "__main__" in content:
                        profile.entry_points.append(item.name)
                except OSError:
                    pass


class NodeDetector(ProjectDetector):
    def detect(
        self,
        root: Path,
        profile: ProjectProfile,
    ) -> None:
        package = root / "package.json"

        if not package.is_file():
            return

        profile.languages.add("javascript")
        profile.configuration_files.append(
            "package.json"
        )

        if (root / "tsconfig.json").is_file():
            profile.languages.add("typescript")
            profile.configuration_files.append(
                "tsconfig.json"
            )

        manager = (
            "pnpm"
            if (root / "pnpm-lock.yaml").is_file()
            else "yarn"
            if (root / "yarn.lock").is_file()
            else "npm"
        )

        profile.package_managers.add(manager)

        try:
            scripts = json.loads(
                package.read_text(
                    encoding="utf-8"
                )
            ).get("scripts", {})
        except (
            OSError,
            json.JSONDecodeError,
        ):
            scripts = {}

        if "test" in scripts:
            profile.test_frameworks.add(
                "node-test"
            )
            profile.test_commands.append(
                [manager, "test"]
            )

        if "build" in scripts:
            profile.build_commands.append(
                [manager, "run", "build"]
            )

        if "typecheck" in scripts:
            profile.build_commands.append(
                [manager, "run", "typecheck"]
            )


class JavaDetector(ProjectDetector):
    def detect(
        self,
        root: Path,
        profile: ProjectProfile,
    ) -> None:
        if (root / "pom.xml").is_file():
            profile.languages.add("java")
            profile.package_managers.add("maven")
            profile.configuration_files.append(
                "pom.xml"
            )
            profile.test_frameworks.add("maven")
            profile.test_commands.append(
                ["mvn", "test"]
            )

        if (
            (root / "build.gradle").is_file()
            or (root / "build.gradle.kts").is_file()
        ):
            profile.languages.add("java")
            profile.package_managers.add("gradle")
            profile.configuration_files.append(
                "build.gradle"
            )
            profile.test_frameworks.add("gradle")
            profile.test_commands.append(
                ["gradle", "test"]
            )


class ProjectDiscovery:
    def __init__(
        self,
        detectors: list[ProjectDetector] | None = None,
    ) -> None:
        self.detectors = (
            detectors
            or [
                PythonDetector(),
                NodeDetector(),
                JavaDetector(),
            ]
        )

    def discover(
        self,
        root: Path | None = None,
    ) -> ProjectProfile:
        root = (
            root or WORKSPACE
        ).resolve()

        profile = ProjectProfile(
            root,
            is_git_repository=(
                root / ".git"
            ).exists(),
        )

        for detector in self.detectors:
            detector.detect(
                root,
                profile,
            )

        files = []

        for item in root.rglob("*"):
            if (
                any(
                    part in _IGNORED
                    for part in item.parts
                )
                or not item.is_file()
            ):
                continue

            files.append(
                item.relative_to(
                    root
                ).as_posix()
            )

        profile.relevant_files = sorted(
            files
        )[:200]

        profile.configuration_files = sorted(
            set(
                profile.configuration_files
            )
        )

        profile.entry_points = sorted(
            set(
                profile.entry_points
            )
        )

        return profile