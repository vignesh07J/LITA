from __future__ import annotations

import unittest

from agent.requirement_parser import RequirementParser
from agent.requirements import ReqKind


class RequirementParserSignatureTests(unittest.TestCase):
    def test_prompt_without_filename_extracts_signature_without_emitted_targetless_requirement(self) -> None:
        for prompt in (
            "Add a function multiply(a, b) that returns a * b",
            "def multiply(a, b): return a * b",
        ):
            with self.subTest(prompt=prompt):
                signatures = RequirementParser.extract_signatures(prompt)
                self.assertEqual(len(signatures), 1)
                self.assertEqual(signatures[0].name, "multiply")
                self.assertEqual(signatures[0].args, ("a", "b"))
                self.assertEqual(signatures[0].defaults, {})
                self.assertEqual(signatures[0].return_expr, "a * b")
                self.assertTrue(signatures[0].has_return)

                parsed = RequirementParser().parse(prompt)
                self.assertEqual(parsed.requirements, [])

    def test_reproduction_create_math_utils_with_def_multiply(self) -> None:
        prompt = "Create math_utils.py with def multiply(a, b): return a * b"
        requirements = RequirementParser().parse(prompt).requirements
        outcome = next(
            req for req in requirements if req.kind is ReqKind.OUTCOME_HOLDS
        )
        self.assertEqual(outcome.target, "math_utils.py")
        self.assertEqual(outcome.expected_symbol, "multiply")
        self.assertEqual(outcome.expected_expression, "a * b")
        self.assertFalse(
            any(req.description == "math_utils.py exists" and req.kind is None for req in requirements)
        )

    def test_reproduction_in_calc_add_def_multiply(self) -> None:
        prompt = "In calc.py, add def multiply(a, b): return a * b"
        requirements = RequirementParser().parse(prompt).requirements
        mod_req = next(
            req for req in requirements if req.kind is ReqKind.MUST_CHANGE
        )
        self.assertEqual(mod_req.target, "calc.py")
        self.assertEqual(mod_req.expected_symbol, "multiply")
        self.assertEqual(mod_req.expected_expression, "a * b")

    def test_reproduction_no_arg_function_add_def_ping_to_server(self) -> None:
        prompt = "Add def ping(): return 'pong' to server.py"
        requirements = RequirementParser().parse(prompt).requirements
        mod_req = next(
            req for req in requirements if req.kind is ReqKind.MUST_CHANGE
        )
        self.assertEqual(mod_req.target, "server.py")
        self.assertEqual(mod_req.expected_symbol, "ping")
        self.assertEqual(mod_req.expected_expression, "'pong'")

        signatures = RequirementParser.extract_signatures(prompt)
        self.assertEqual(len(signatures), 1)
        self.assertEqual(signatures[0].name, "ping")
        self.assertEqual(signatures[0].args, ())
        self.assertEqual(signatures[0].defaults, {})
        self.assertEqual(signatures[0].return_expr, "'pong'")
        self.assertTrue(signatures[0].has_return)

        pass_sigs = RequirementParser.extract_signatures("def ready(): pass")
        self.assertEqual(len(pass_sigs), 1)
        self.assertEqual(pass_sigs[0].name, "ready")
        self.assertEqual(pass_sigs[0].args, ())
        self.assertIsNone(pass_sigs[0].return_expr)
        self.assertFalse(pass_sigs[0].has_return)

    def test_function_with_default_arguments(self) -> None:
        code_prompt = "Create greetings.py with def greet(name='world', excited=False): return name"
        code_sigs = RequirementParser.extract_signatures(code_prompt)
        self.assertEqual(len(code_sigs), 1)
        self.assertEqual(code_sigs[0].name, "greet")
        self.assertEqual(code_sigs[0].args, ("name", "excited"))
        self.assertEqual(code_sigs[0].defaults, {"name": "'world'", "excited": "False"})
        self.assertEqual(code_sigs[0].return_expr, "name")
        self.assertTrue(code_sigs[0].has_return)

        requirements = RequirementParser().parse(code_prompt).requirements
        outcome = next(
            req for req in requirements if req.kind is ReqKind.OUTCOME_HOLDS
        )
        self.assertEqual(outcome.target, "greetings.py")
        self.assertEqual(outcome.expected_symbol, "greet")
        self.assertEqual(outcome.expected_expression, "name")

        nl_prompt = "Edit tax.py to add function total(price, rate=0.1) that returns price * (1 + rate)"
        nl_sigs = RequirementParser.extract_signatures(nl_prompt)
        self.assertEqual(len(nl_sigs), 1)
        self.assertEqual(nl_sigs[0].name, "total")
        self.assertEqual(nl_sigs[0].args, ("price", "rate"))
        self.assertEqual(nl_sigs[0].defaults, {"rate": "0.1"})
        self.assertEqual(nl_sigs[0].return_expr, "price * (1 + rate)")

    def test_invalid_python_falls_back_without_crashing(self) -> None:
        invalid_prompts = [
            "def broken(a, b: return a * b",
            "Create broken.py with def (a, b): return",
            "Edit broken.py to add def multiply(a, b: return a *",
            "Not valid python at all: {{{ )) def ???",
        ]
        for prompt in invalid_prompts:
            with self.subTest(prompt=prompt):
                self.assertEqual(RequirementParser.extract_signatures(prompt), [])
                RequirementParser().parse(prompt)

        fallback_create = RequirementParser().parse("Create broken.py with def (a, b): return")
        self.assertEqual(len(fallback_create.requirements), 1)
        self.assertEqual(fallback_create.requirements[0].description, "broken.py exists")
        self.assertIsNone(fallback_create.requirements[0].kind)
        self.assertIsNone(fallback_create.requirements[0].expected_symbol)
        self.assertIsNone(fallback_create.requirements[0].expected_expression)

    def test_def_multiply_and_add_tests_in_test_calc(self) -> None:
        prompt = "def multiply(a, b): return a * b and add tests in test_calc.py"
        signatures = RequirementParser.extract_signatures(prompt)
        self.assertEqual(len(signatures), 1)
        self.assertEqual(signatures[0].name, "multiply")
        self.assertEqual(signatures[0].args, ("a", "b"))
        self.assertEqual(signatures[0].return_expr, "a * b")
        self.assertTrue(signatures[0].has_return)

        requirements = RequirementParser().parse(prompt).requirements
        mod_req = next(
            req for req in requirements if req.kind is ReqKind.MUST_CHANGE
        )
        self.assertEqual(mod_req.target, "test_calc.py")
        self.assertEqual(mod_req.expected_symbol, "multiply")
        self.assertEqual(mod_req.expected_expression, "a * b")


if __name__ == "__main__":
    unittest.main()
