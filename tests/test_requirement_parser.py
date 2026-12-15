from __future__ import annotations

import unittest

from agent.requirement_parser import RequirementParser
from agent.requirements import ReqKind
from security.permissions import WORKSPACE

LIVE_PROMPT = (
    "In `lita_approval_final_probe.py`, ensure that `multiply(a, b)` returns `a * b` "
    "and that its unit test verifies `multiply(4, 3) == 12`. If both requirements are "
    "already satisfied, do not modify the file unnecessarily. Run the relevant unit "
    "tests, confirm they pass, and report the result. If either requirement is missing "
    "or incorrect, make only the necessary change and run the tests again."
)


class RequirementParserRegressionTests(unittest.TestCase):
    def test_windows_absolute_and_workspace_relative_paths_normalize_consistently(self) -> None:
        filename = "lita_workflow_probe.py"
        absolute_path = str(WORKSPACE / filename)

        absolute = RequirementParser().parse(f"Inspect `{absolute_path}`.")
        relative = RequirementParser().parse(f"Inspect {filename}.")

        self.assertEqual(
            [requirement.description for requirement in absolute.requirements],
            [f"{filename} exists"],
        )
        self.assertEqual(
            [requirement.target for requirement in absolute.requirements],
            [filename],
        )
        self.assertEqual(
            [requirement.description for requirement in absolute.requirements],
            [requirement.description for requirement in relative.requirements],
        )

    def test_live_prompt_produces_typed_function_outcome_and_test_requirements(self) -> None:
        requirements = RequirementParser().parse(LIVE_PROMPT).requirements
        outcome = next(
            requirement
            for requirement in requirements
            if requirement.kind is ReqKind.OUTCOME_HOLDS
        )

        self.assertEqual(outcome.target, "lita_approval_final_probe.py")
        self.assertEqual(outcome.expected_symbol, "multiply")
        self.assertEqual(outcome.expected_expression, "a * b")
        self.assertFalse(
            any(
                requirement.description == "lita_approval_final_probe.py exists"
                and requirement.kind is None
                for requirement in requirements
            )
        )
        self.assertTrue(
            any(requirement.kind is ReqKind.TESTS_PASS for requirement in requirements)
        )


if __name__ == "__main__":
    unittest.main()
