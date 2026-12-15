from agent.state import (
    AgentState,
    AgentStatus,
)

from agent.planner import Planner
from agent.executor import AgentExecutor


class Agent:
    """
    Autonomous agent loop.

    Flow:

        Task
          ↓
        Qwen decides next action
          ↓
        Execute
          ↓
        Observe result
          ↓
        Detect failure / repetition / no-op
          ↓
        Qwen decides again
          ↓
        Validate changes
          ↓
        Fix failures if necessary
          ↓
        Complete
    """

    MAX_STEPS = 12
    MAX_IDENTICAL_ACTIONS = 2

    MODIFICATION_TOOLS = {
        "create_file",
        "edit_file",
        "delete_file",
    }

    VALIDATION_TOOLS = {
        "run_terminal",
        "read_file",
    }

    def __init__(self):
        self.planner = Planner()
        self.executor = AgentExecutor()
        self.current_state = None

    def run(
        self,
        task: str,
    ) -> AgentState:

        task = task.strip()

        if not task:
            state = AgentState(task="")
            state.fail(
                "Agent task cannot be empty."
            )
            return state

        state = AgentState(task=task)
        self.current_state = state

        history = []

        modification_made = False
        validation_performed = False

        recent_actions = []

        for _ in range(self.MAX_STEPS):

            # --------------------------------------------------
            # THINK / PLAN
            # --------------------------------------------------

            state.status = AgentStatus.PLANNING

            try:
                action = self.planner.decide_next_action(
                    task,
                    history,
                )

            except Exception as error:
                state.fail(
                    f"Planning failed: {error}"
                )
                return state

            # --------------------------------------------------
            # FORCE VALIDATION AFTER A REAL MODIFICATION
            # --------------------------------------------------

            if (
                modification_made
                and not validation_performed
            ):

                validation_action = (
                    self._create_validation_action(
                        state
                    )
                )

                if validation_action is not None:
                    action = validation_action

            # --------------------------------------------------
            # TASK COMPLETE
            # --------------------------------------------------

            if action.tool == "done":

                if (
                    modification_made
                    and not validation_performed
                ):
                    history.append(
                        {
                            "step": 0,
                            "action": (
                                "Completion blocked because "
                                "validation is required."
                            ),
                            "tool": "validation_required",
                            "arguments": {},
                            "result": (
                                "Changes must be validated "
                                "before completion."
                            ),
                            "success": False,
                        }
                    )

                    continue

                state.status = AgentStatus.VALIDATING
                state.complete()

                return state

            # --------------------------------------------------
            # REPETITION DETECTION
            # --------------------------------------------------

            action_signature = (
                action.tool,
                str(action.arguments),
            )

            recent_actions.append(
                action_signature
            )

            if len(recent_actions) > 4:
                recent_actions.pop(0)

            identical_count = (
                recent_actions.count(
                    action_signature
                )
            )

            if (
                identical_count
                >= self.MAX_IDENTICAL_ACTIONS
            ):

                history.append(
                    {
                        "step": 0,
                        "action": (
                            "Repeated action blocked"
                        ),
                        "tool": action.tool,
                        "arguments": action.arguments,
                        "result": (
                            "This exact action has already "
                            "been attempted repeatedly. "
                            "Choose a different action."
                        ),
                        "success": False,
                    }
                )

                continue

            # --------------------------------------------------
            # EXECUTE
            # --------------------------------------------------

            state.status = AgentStatus.EXECUTING

            step = state.add_step(
                action=action.action,
                tool=action.tool,
                arguments=action.arguments,
            )

            try:

                result = self.executor.execute(
                    action.tool,
                    action.arguments,
                )

                success = self._is_successful_result(
                    result
                )

            except KeyboardInterrupt:

                state.fail(
                    "Agent execution was interrupted."
                )

                return state

            except Exception as error:

                result = str(error)
                success = False

            state.complete_step(
                step,
                result,
                success,
            )

            # --------------------------------------------------
            # TRACK REAL MODIFICATIONS
            # --------------------------------------------------

            if action.tool in self.MODIFICATION_TOOLS:

                if (
                    success
                    and result
                    and "No changes were necessary"
                    not in result
                ):
                    modification_made = True
                    validation_performed = False

            # --------------------------------------------------
            # TRACK VALIDATION
            # --------------------------------------------------

            if (
                action.tool in self.VALIDATION_TOOLS
                and success
            ):
                validation_performed = True

            # --------------------------------------------------
            # OBSERVE
            # --------------------------------------------------

            history.append(
                {
                    "step": step.number,
                    "action": action.action,
                    "tool": action.tool,
                    "arguments": action.arguments,
                    "result": result,
                    "success": success,
                }
            )

            # --------------------------------------------------
            # FAILURE / NO-OP
            # --------------------------------------------------

            if not success:

                state.status = AgentStatus.PLANNING

                continue

        # --------------------------------------------------
        # STEP LIMIT
        # --------------------------------------------------

        state.fail(
            "Agent stopped after reaching the "
            f"{self.MAX_STEPS}-step limit."
        )

        return state

    def _create_validation_action(
        self,
        state: AgentState,
    ):
        """
        Force validation after a successful file change.

        Python files use py_compile because it does not
        execute interactive programs.
        """

        modified_python_files = []

        for step in state.steps:

            if step.tool not in self.MODIFICATION_TOOLS:
                continue

            path = step.arguments.get("path")

            if not isinstance(path, str):
                continue

            if path.lower().endswith(".py"):

                if (
                    step.success
                    and "No changes were necessary"
                    not in step.result
                ):
                    modified_python_files.append(
                        path
                    )

        if not modified_python_files:
            return None

        path = modified_python_files[-1]

        from agent.planner import PlannedAction

        return PlannedAction(
            action=(
                f"Validate Python syntax in {path}"
            ),
            tool="run_terminal",
            arguments={
                "command": (
                    f"python -m py_compile {path}"
                )
            },
        )

    @staticmethod
    def _is_successful_result(
        result: str,
    ) -> bool:

        failure_prefixes = (
            "Agent executor error:",
            "Access denied:",
            "File does not exist:",
            "Not a file:",
            "Not a directory:",
            "Windows denied",
            "Failed to",
            "Invalid",
            "Error:",
            "The user rejected",
            "Command timed out",
            "Exit code: 1",
            "Exit code: 2",
        )

        if result.startswith(
            failure_prefixes
        ):
            return False

        if "No changes were necessary" in result:
            return False

        return True


agent = Agent()