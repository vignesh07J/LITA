from abc import ABC, abstractmethod
from typing import Any


class LLMProvider(ABC):
    """
    Abstract interface for Lita's language-model providers.

    The rest of Lita should depend on this interface rather
    than directly depending on a specific LLM SDK.
    """

    @abstractmethod
    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[Any] | None = None,
        stream: bool = False,
        think: bool | str | None = None,
        format: str | dict | None = None,
        keep_alive: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> Any:
        """
        Send a chat request to the configured language model.

        Implementations may translate this common interface
        into provider-specific SDK/API calls.
        """
        raise NotImplementedError