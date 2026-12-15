import ast
import operator


class SafeCalculator:
    """
    Safe mathematical expression evaluator.

    Only basic arithmetic operations are allowed.
    No Python functions, imports, variables, or system access.
    """

    OPERATORS = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
        ast.USub: operator.neg,
        ast.UAdd: operator.pos,
    }

    def evaluate(self, expression: str):
        expression = expression.strip()

        if not expression:
            return "Expression cannot be empty."

        if len(expression) > 500:
            return "Expression is too long."

        try:
            tree = ast.parse(
                expression,
                mode="eval",
            )

            result = self._evaluate_node(tree.body)

            return str(result)

        except ZeroDivisionError:
            return "Error: division by zero."

        except (ValueError, TypeError, SyntaxError):
            return "Invalid mathematical expression."

        except OverflowError:
            return "Calculation result is too large."

        except Exception as error:
            return f"Calculator error: {error}"

    def _evaluate_node(self, node):

        if isinstance(node, ast.Constant):

            if isinstance(node.value, bool):
                raise ValueError

            if isinstance(
                node.value,
                (int, float),
            ):
                return node.value

            raise ValueError

        if isinstance(node, ast.BinOp):

            operation = self.OPERATORS.get(
                type(node.op)
            )

            if operation is None:
                raise ValueError

            left = self._evaluate_node(
                node.left
            )

            right = self._evaluate_node(
                node.right
            )

            # Prevent accidentally expensive
            # exponent calculations.
            if isinstance(
                node.op,
                ast.Pow,
            ):
                if abs(right) > 100:
                    raise ValueError

                if abs(left) > 1000000:
                    raise ValueError

            return operation(
                left,
                right,
            )

        if isinstance(node, ast.UnaryOp):

            operation = self.OPERATORS.get(
                type(node.op)
            )

            if operation is None:
                raise ValueError

            operand = self._evaluate_node(
                node.operand
            )

            return operation(operand)

        raise ValueError


calculator = SafeCalculator()


def calculate(expression: str) -> str:
    """
    Calculate a mathematical expression safely.
    """

    return calculator.evaluate(expression)