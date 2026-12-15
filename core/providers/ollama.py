from typing import Any

import ollama

from core.config import (
    MODEL_NAME,
    KEEP_ALIVE,
    CONTEXT_SIZE,
    FAST_THINKING,
)

from core.providers.base import LLMProvider


class OllamaProvider(LLMProvider):
    """
    Ollama implementation of Lita's LLM provider interface.
    """

    def __init__(
        self,
        model: str = MODEL_NAME,
        keep_alive: str = KEEP_ALIVE,
        context_size: int = CONTEXT_SIZE,
        thinking: bool | str | None = FAST_THINKING,
    ):
        self.model = model
        self.keep_alive = keep_alive
        self.context_size = context_size
        self.thinking = thinking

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

        if think is None:
            think = self.thinking

        if keep_alive is None:
            keep_alive = self.keep_alive

        if options is None:
            options = {}

        merged_options = {
            "num_ctx": self.context_size,
            **options,
        }

        return ollama.chat(
            model=self.model,
            messages=messages,
            tools=tools,
            stream=stream,
            think=think,
            format=format,
            keep_alive=keep_alive,
            options=merged_options,
        )