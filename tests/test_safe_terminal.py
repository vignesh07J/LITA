from __future__ import annotations

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from security.permissions import WORKSPACE
from tools.safe_terminal import run_safe_terminal


class SafeTerminalWorkspaceTests(unittest.TestCase):
    def test_missing_unittest_start_directory_reports_workspace_scope(self) -> None:
        with patch("tools.safe_terminal.shutil.which", return_value="python"), \
             patch.object(Path, "is_dir", return_value=False):
            with patch("tools.safe_terminal.request_approval") as approval, \
                 patch("tools.safe_terminal.subprocess.run") as run:
                result = run_safe_terminal(
                    "python -m unittest discover -s tests -v"
                )

        self.assertIn("does not exist inside Lita's workspace", result)
        self.assertIn(str(WORKSPACE.resolve()), result)
        approval.assert_not_called()
        run.assert_not_called()

    def test_unittest_runs_within_the_configured_workspace(self) -> None:
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="ok",
            stderr="",
        )
        with patch("tools.safe_terminal.shutil.which", return_value="python"), \
             patch.object(Path, "is_dir", return_value=True):
            with patch("tools.safe_terminal.request_approval", return_value=True), \
                 patch("tools.safe_terminal.subprocess.run", return_value=completed) as run:
                result = run_safe_terminal(
                    "python -m unittest discover -s tests -v"
                )

        self.assertIn("Exit code: 0", result)
        self.assertEqual(run.call_args.kwargs["cwd"], WORKSPACE)


if __name__ == "__main__":
    unittest.main()
