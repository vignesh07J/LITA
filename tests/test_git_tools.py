"""Focused tests for the read-only Git integration tools."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


def _run_git_in(path: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=path,
        capture_output=True,
        check=True,
    )


def _make_repo_with_commit(path: Path) -> None:
    _run_git_in(path, "init")
    _run_git_in(path, "config", "user.email", "test@test.com")
    _run_git_in(path, "config", "user.name", "Test")

    readme = path / "README.md"
    readme.write_text("# Test", encoding="utf-8")

    _run_git_in(path, "add", ".")
    _run_git_in(path, "commit", "-m", "initial")


def _make_empty_repo(path: Path) -> None:
    _run_git_in(path, "init")


def _repo_state(path: Path) -> tuple[str, str]:
    """Return (HEAD hash, porcelain status) for a repo."""
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=path,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()

    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=path,
        capture_output=True,
        text=True,
        check=False,
    ).stdout

    return head, status


class TestGitRepositoryDetection(unittest.TestCase):
    def test_discovery_detects_git_repository(self) -> None:
        from project.discovery import ProjectDiscovery

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            _make_repo_with_commit(tmp_path)

            profile = ProjectDiscovery().discover(tmp_path)

            self.assertTrue(profile.is_git_repository)


class TestGitStatus(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

        _make_repo_with_commit(self.tmp_path)

        self._patcher = patch(
            "tools.git_tools.WORKSPACE",
            str(self.tmp_path),
        )
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmp.cleanup()

    def test_status_returns_string(self) -> None:
        from tools.git_tools import git_status

        result = git_status()

        self.assertIsInstance(result, str)

    def test_status_on_clean_repo(self) -> None:
        from tools.git_tools import git_status

        result = git_status()

        self.assertNotIn("error:", result.lower())


class TestGitBranch(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

        _make_repo_with_commit(self.tmp_path)

        self._patcher = patch(
            "tools.git_tools.WORKSPACE",
            str(self.tmp_path),
        )
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmp.cleanup()

    def test_branch_returns_current(self) -> None:
        from tools.git_tools import git_branch

        result = git_branch()

        self.assertTrue(result.strip())

    def test_unborn_repo_returns_friendly_message(self) -> None:
        from tools.git_tools import git_branch

        empty_tmp = tempfile.TemporaryDirectory()
        empty_path = Path(empty_tmp.name)

        _make_empty_repo(empty_path)

        try:
            with patch(
                "tools.git_tools.WORKSPACE",
                str(empty_path),
            ):
                result = git_branch()

            self.assertTrue(
                "no branch" in result.lower()
                or "unborn" in result.lower()
            )
        finally:
            empty_tmp.cleanup()


class TestGitLog(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

        _make_repo_with_commit(self.tmp_path)

        self._patcher = patch(
            "tools.git_tools.WORKSPACE",
            str(self.tmp_path),
        )
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmp.cleanup()

    def test_empty_repo_returns_friendly_message(self) -> None:
        from tools.git_tools import git_log

        empty_tmp = tempfile.TemporaryDirectory()
        empty_path = Path(empty_tmp.name)

        _make_empty_repo(empty_path)

        try:
            with patch(
                "tools.git_tools.WORKSPACE",
                str(empty_path),
            ):
                result = git_log()

            self.assertTrue(
                "no commits" in result.lower()
                or "empty" in result.lower()
            )
        finally:
            empty_tmp.cleanup()

    def test_with_commits_returns_log(self) -> None:
        from tools.git_tools import git_log

        result = git_log(limit=5)

        self.assertIn("initial", result.lower())

    def test_limit_is_clamped(self) -> None:
        from tools.git_tools import git_log

        result = git_log(limit=0)

        self.assertNotIn(
            "error:",
            result.lower().split("\n")[0],
        )


class TestGitDiff(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)

        _make_repo_with_commit(self.tmp_path)

        self._patcher = patch(
            "tools.git_tools.WORKSPACE",
            str(self.tmp_path),
        )
        self._patcher.start()

    def tearDown(self) -> None:
        self._patcher.stop()
        self._tmp.cleanup()

    def test_no_changes_returns_no_output(self) -> None:
        from tools.git_tools import git_diff

        result = git_diff()

        self.assertTrue(
            "(no output)" in result.lower()
            or result.strip() == ""
        )

    def test_with_changes_shows_diff(self) -> None:
        from tools.git_tools import git_diff

        readme = self.tmp_path / "README.md"
        readme.write_text(
            "# Test\nNew line",
            encoding="utf-8",
        )

        result = git_diff()

        self.assertTrue(
            "new line" in result.lower()
            or "+" in result
        )


class TestReadOnlyBehavior(unittest.TestCase):
    """Behavioral tests: verify tools do not modify repository state."""

    def _assert_unchanged(self, tool_fn, *args) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            _make_repo_with_commit(tmp_path)

            before_head, before_status = _repo_state(tmp_path)

            with patch(
                "tools.git_tools.WORKSPACE",
                str(tmp_path),
            ):
                tool_fn(*args)

            after_head, after_status = _repo_state(tmp_path)

            self.assertEqual(
                before_head,
                after_head,
                "HEAD changed",
            )
            self.assertEqual(
                before_status,
                after_status,
                "working tree changed",
            )

    def test_git_status_does_not_modify_repo(self) -> None:
        from tools.git_tools import git_status

        self._assert_unchanged(git_status)

    def test_git_diff_does_not_modify_repo(self) -> None:
        from tools.git_tools import git_diff

        self._assert_unchanged(git_diff)

    def test_git_log_does_not_modify_repo(self) -> None:
        from tools.git_tools import git_log

        self._assert_unchanged(git_log, 5)

    def test_git_branch_does_not_modify_repo(self) -> None:
        from tools.git_tools import git_branch

        self._assert_unchanged(git_branch)


class TestWorkspaceBoundary(unittest.TestCase):
    def test_nonexistent_workspace_returns_error(self) -> None:
        from tools.git_tools import git_status

        fake_path = (
            Path(tempfile.gettempdir())
            / "lita_nonexistent_12345_xyz"
        )

        with patch(
            "tools.git_tools.WORKSPACE",
            str(fake_path),
        ):
            result = git_status()

        self.assertIn("error", result.lower())

    def test_non_git_workspace_returns_error(self) -> None:
        from tools.git_tools import git_status

        with tempfile.TemporaryDirectory() as tmp:
            with patch(
                "tools.git_tools.WORKSPACE",
                tmp,
            ):
                result = git_status()

            self.assertTrue(
                "error" in result.lower()
                or "not a git repository" in result.lower()
            )


if __name__ == "__main__":
    unittest.main()