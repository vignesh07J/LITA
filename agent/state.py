from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AgentStatus(Enum):
    IDLE = "idle"
    PLANNING = "planning"
    EXECUTING = "executing"
    VALIDATING = "validating"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


@dataclass
class AgentStep:
    number: int
    action: str
    tool: str | None = None
    arguments: dict[str, Any] = field(
        default_factory=dict
    )
    result: str = ""
    success: bool = False


@dataclass
class AgentState:
    task: str
    status: AgentStatus = AgentStatus.IDLE
    steps: list[AgentStep] = field(
        default_factory=list
    )
    current_step: int = 0
    error: str | None = None

    def add_step(
        self,
        action: str,
        tool: str | None = None,
        arguments: dict[str, Any] | None = None,
    ) -> AgentStep:

        self.current_step += 1

        step = AgentStep(
            number=self.current_step,
            action=action,
            tool=tool,
            arguments=arguments or {},
        )

        self.steps.append(step)

        return step

    def complete_step(
        self,
        step: AgentStep,
        result: str,
        success: bool = True,
    ):

        step.result = str(result)
        step.success = success

    def fail(
        self,
        error: str,
    ):

        self.status = AgentStatus.FAILED
        self.error = error

    def stop(self):

        self.status = AgentStatus.STOPPED

    def complete(self):

        self.status = AgentStatus.COMPLETED