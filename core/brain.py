import re

from core.config import (
    MODEL_NAME,
    KEEP_ALIVE,
    CONTEXT_SIZE,
    FAST_THINKING,
)
from core.conversation import Conversation
from core.prompts import get_system_prompt

from ollama import chat

from tools.files import list_files, read_file, edit_file
from tools.web import web_search
from tools.calculator import calculate
from tools.terminal import run_terminal
from tools.system import get_system_info

from tools.memory import (
    save_memory,
    search_memory,
    recent_memories,
    update_memory,
    delete_memory,
)

from memory.memory import memory


class LitaBrain:
    def __init__(self):
        self.conversation = Conversation(
            get_system_prompt()
        )

        self.tools = [
            list_files,
            read_file,
            edit_file,
            save_memory,
            search_memory,
            recent_memories,
            update_memory,
            delete_memory,
            web_search,
            calculate,
            run_terminal,
            get_system_info,
        ]

        self.available_functions = {
            "list_files": list_files,
            "read_file": read_file,
            "edit_file": edit_file,
            "save_memory": save_memory,
            "search_memory": search_memory,
            "recent_memories": recent_memories,
            "update_memory": update_memory,
            "delete_memory": delete_memory,
            "web_search": web_search,
            "calculate": calculate,
            "run_terminal": run_terminal,
            "get_system_info": get_system_info,
        }

    def _execute_tool(self, tool_call):
        name = tool_call.function.name
        arguments = tool_call.function.arguments

        function = self.available_functions.get(name)

        if function is None:
            return f"Tool '{name}' is not available."

        try:
            return function(**arguments)

        except Exception as error:
            return f"Tool error: {error}"

    def _handle_explicit_memory_request(
        self,
        user_message: str,
    ):
        patterns = [
            r"^\s*remember\s+(?:that\s+)?(.+?)\s*$",
            r"^\s*save\s+(?:this\s+)?(?:to\s+memory\s*[:\-]?\s*)?(.+?)\s*$",
            r"^\s*store\s+(?:that\s+)?(.+?)\s*$",
        ]

        for pattern in patterns:
            match = re.match(
                pattern,
                user_message,
                re.IGNORECASE,
            )

            if match:
                content = match.group(1).strip()

                if not content:
                    return None

                result = save_memory(content)

                self.conversation.add_user_message(
                    user_message
                )

                self.conversation.add_assistant_message(
                    result
                )

                return result

        return None

    def _handle_memory_question(
        self,
        user_message: str,
    ):
        normalized = user_message.lower().strip()

        memory_phrases = [
            "what do you remember",
            "what you remember",
            "show my memories",
            "show me my memories",
            "what memories do you have",
            "what have you remembered",
        ]

        if not any(
            phrase in normalized
            for phrase in memory_phrases
        ):
            return None

        results = recent_memories()

        self.conversation.add_user_message(
            user_message
        )

        self.conversation.add_assistant_message(
            results
        )

        return results

    def _get_relevant_memory_context(
        self,
        user_message: str,
    ):
        try:
            results = memory.search(
                user_message,
                limit=3,
            )
        except Exception:
            return ""

        if not results:
            return ""

        relevant = [
            item
            for item in results
            if item["similarity"] >= 0.55
        ]

        if not relevant:
            return ""

        lines = [
            "Relevant long-term memories:"
        ]

        for item in relevant:
            lines.append(
                f"- {item['content']}"
            )

        return "\n".join(lines)

    def _looks_like_arithmetic(
        self,
        user_message: str,
    ) -> bool:
        """
        Detect simple arithmetic requests so obvious
        calculations are handled deterministically.
        """

        text = user_message.lower().strip()

        if not text:
            return False

        arithmetic_words = [
            "calculate",
            "what is",
            "what's",
            "solve",
            "compute",
        ]

        if not any(
            word in text
            for word in arithmetic_words
        ):
            return False

        expression = text

        for phrase in arithmetic_words:
            expression = expression.replace(
                phrase,
                "",
            )

        expression = expression.strip()
        expression = expression.replace("?", "")
        expression = expression.replace(",", "")

        if not expression:
            return False

        allowed_characters = set(
            "0123456789+-*/().% "
        )

        return all(
            character in allowed_characters
            for character in expression
        ) and any(
            operator in expression
            for operator in "+-*/%"
        )

    def _extract_arithmetic_expression(
        self,
        user_message: str,
    ) -> str:
        expression = user_message.lower().strip()

        prefixes = [
            "calculate",
            "what is",
            "what's",
            "solve",
            "compute",
        ]

        for prefix in prefixes:
            expression = expression.replace(
                prefix,
                "",
                1,
            )

        expression = expression.replace(
            "?",
            "",
        )

        expression = expression.replace(
            ",",
            "",
        )

        return expression.strip()

    def ask(
        self,
        user_message: str,
        on_token=None,
        on_tool=None,
    ) -> str:

        memory_result = (
            self._handle_explicit_memory_request(
                user_message
            )
        )

        if memory_result is not None:

            if on_token:
                on_token(memory_result)

            return memory_result

        memory_result = (
            self._handle_memory_question(
                user_message
            )
        )

        if memory_result is not None:

            if on_token:
                on_token(memory_result)

            return memory_result

        # -------------------------------------------------
        # DETERMINISTIC CALCULATOR ROUTING
        # -------------------------------------------------

        if self._looks_like_arithmetic(
            user_message
        ):
            expression = (
                self._extract_arithmetic_expression(
                    user_message
                )
            )

            calculation_result = calculate(
                expression
            )

            self.conversation.add_user_message(
                user_message
            )

            self.conversation.add_assistant_message(
                calculation_result
            )

            if on_tool:
                on_tool(
                    "calculate",
                    "Calculation completed."
                )

            if on_token:
                on_token(
                    f"The result is **{calculation_result}**."
                )

            return (
                f"The result is "
                f"**{calculation_result}**."
            )

        self.conversation.add_user_message(
            user_message
        )

        memory_context = (
            self._get_relevant_memory_context(
                user_message
            )
        )

        messages = (
            self.conversation.get_messages()
        )

        if memory_context:
            messages.append(
                {
                    "role": "system",
                    "content": (
                        memory_context
                        + "\n\n"
                        "Use these memories only when "
                        "they are relevant to the current "
                        "request. Do not mention that you "
                        "searched memory unless the user "
                        "asks."
                    ),
                }
            )

        final_response = ""

        while True:

            response = chat(
                model=MODEL_NAME,
                messages=messages,
                tools=self.tools,
                stream=True,
                think=FAST_THINKING,
                keep_alive=KEEP_ALIVE,
                options={
                    "num_ctx": CONTEXT_SIZE,
                },
            )

            full_response = ""
            tool_calls = []

            for chunk in response:

                if chunk.message.content:

                    content = chunk.message.content

                    full_response += content
                    final_response += content

                    if on_token:
                        on_token(content)

                    else:
                        print(
                            content,
                            end="",
                            flush=True,
                        )

                if chunk.message.tool_calls:
                    tool_calls.extend(
                        chunk.message.tool_calls
                    )

            if not tool_calls:

                self.conversation.add_assistant_message(
                    full_response
                )

                return final_response

            formatted_tool_calls = []

            for tool_call in tool_calls:

                formatted_tool_calls.append(
                    {
                        "function": {
                            "name": (
                                tool_call.function.name
                            ),
                            "arguments": (
                                tool_call.function.arguments
                            ),
                        }
                    }
                )

            self.conversation.add_assistant_tool_message(
                formatted_tool_calls
            )

            for tool_call in tool_calls:

                tool_name = (
                    tool_call.function.name
                )

                if on_tool:
                    on_tool(
                        tool_name,
                        "Running tool..."
                    )

                else:
                    print(
                        f"\n[Lita is using: "
                        f"{tool_name}]",
                        flush=True,
                    )

                result = self._execute_tool(
                    tool_call
                )

                self.conversation.add_tool_result(
                    tool_name,
                    result,
                )

                if on_tool:
                    on_tool(
                        tool_name,
                        "Tool completed."
                    )

            messages = (
                self.conversation.get_messages()
            )

            if memory_context:
                messages.append(
                    {
                        "role": "system",
                        "content": (
                            memory_context
                            + "\n\n"
                            "Use these memories only "
                            "when they are relevant "
                            "to the current request."
                        ),
                    }
                )


brain = LitaBrain()