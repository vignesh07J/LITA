from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.config import MAX_HISTORY_MESSAGES


class Conversation:
    """
    Manages Lita's short-term conversation history.

    The system prompt is kept separately so it is never accidentally
    removed when old messages are trimmed.
    """

    def __init__(
        self,
        system_prompt: str = "",
        conversation_id: str = "",
        title: str = "",
        created_at: str = "",
        updated_at: str = "",
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.system_prompt = system_prompt
        self.conversation_id = conversation_id
        self.title = title
        now = datetime.now(timezone.utc).isoformat()
        self.created_at = created_at or now
        self.updated_at = updated_at or now
        self.messages: list[dict[str, Any]] = []
        self._on_change = on_change

    def add_user_message(self, content: str) -> None:
        """Add a message from the user."""
        self.messages.append(
            {
                "role": "user",
                "content": content,
            }
        )
        self._trim()
        self.updated_at = datetime.now(timezone.utc).isoformat()
        if not self.title:
            cleaned = content.strip().replace("\n", " ")
            self.title = cleaned[:50] if len(cleaned) <= 50 else cleaned[:47] + "..."
        if self._on_change:
            self._on_change()

    def add_assistant_message(self, content: str) -> None:
        """Add a normal assistant response."""
        self.messages.append(
            {
                "role": "assistant",
                "content": content,
            }
        )
        self._trim()
        self.updated_at = datetime.now(timezone.utc).isoformat()
        if self._on_change:
            self._on_change()

    def add_assistant_tool_message(self, tool_calls: Any) -> None:
        """Add an assistant message containing tool calls."""
        self.messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": tool_calls,
            }
        )
        self._trim()
        self.updated_at = datetime.now(timezone.utc).isoformat()
        if self._on_change:
            self._on_change()

    def add_tool_result(self, tool_name: str, content: str) -> None:
        """Add the result returned by a tool."""
        self.messages.append(
            {
                "role": "tool",
                "tool_name": tool_name,
                "content": str(content),
            }
        )
        self._trim()
        self.updated_at = datetime.now(timezone.utc).isoformat()
        if self._on_change:
            self._on_change()

    def get_messages(self) -> list[dict[str, Any]]:
        """
        Return messages in the format expected by Ollama.

        The system prompt is always the first message.
        """
        return [
            {
                "role": "system",
                "content": self.system_prompt,
            },
            *self.messages,
        ]

    def clear(self) -> None:
        """Clear the current conversation messages."""
        self.messages.clear()
        self.updated_at = datetime.now(timezone.utc).isoformat()
        if self._on_change:
            self._on_change()

    def _trim(self) -> None:
        """
        Keep only the most recent messages.

        This prevents conversation history from growing forever,
        which would eventually increase processing time and memory use.
        """
        if len(self.messages) > MAX_HISTORY_MESSAGES:
            self.messages = self.messages[-MAX_HISTORY_MESSAGES:]

    def message_count(self) -> int:
        """Return the number of active conversation messages."""
        return len(self.messages)

    def to_history_list(self) -> list[dict[str, str]]:
        """Return the active user and assistant messages for context passing."""
        return list(self.messages)

    def rollback_last_user_message(self) -> None:
        """Rollback the last message if it was a user message (e.g. on generation failure)."""
        if self.messages and self.messages[-1].get("role") == "user":
            self.messages.pop()
            self.updated_at = datetime.now(timezone.utc).isoformat()
            if self._on_change:
                self._on_change()


class ConversationStore:
    """Manages persistent, isolated conversation histories keyed by conversation_id."""

    def __init__(
        self,
        system_prompt: str = "",
        db_path: Path | str | None = None,
    ) -> None:
        self.system_prompt = system_prompt
        self.db_path = Path(db_path) if db_path is not None else None
        self._conversations: dict[str, Conversation] = {}
        if self.db_path is not None:
            self._init_db()

    def _init_db(self) -> None:
        if self.db_path is None:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    messages_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_conversations_updated_at
                ON conversations(updated_at DESC)
                """
            )

    @contextmanager
    def _get_connection(self) -> Iterator[sqlite3.Connection]:
        if self.db_path is None:
            raise RuntimeError("Database path is not configured.")
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _save_conversation(self, conv: Conversation) -> None:
        if self.db_path is None or not conv.conversation_id:
            return
        messages_json = json.dumps(conv.messages, ensure_ascii=False)
        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO conversations (
                    conversation_id,
                    title,
                    created_at,
                    updated_at,
                    messages_json
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    title = excluded.title,
                    updated_at = excluded.updated_at,
                    messages_json = excluded.messages_json
                """,
                (
                    conv.conversation_id,
                    conv.title or "New Conversation",
                    conv.created_at,
                    conv.updated_at,
                    messages_json,
                ),
            )

    def get(self, conversation_id: str) -> Conversation:
        if conversation_id in self._conversations:
            return self._conversations[conversation_id]

        if self.db_path is not None:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    """
                    SELECT conversation_id, title, created_at, updated_at, messages_json
                    FROM conversations
                    WHERE conversation_id = ?
                    """,
                    (conversation_id,),
                ).fetchone()
                if row is not None:
                    try:
                        messages = json.loads(row["messages_json"])
                    except Exception:
                        messages = []
                    conv = Conversation(
                        system_prompt=self.system_prompt,
                        conversation_id=conversation_id,
                        title=row["title"],
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                        on_change=lambda cid=conversation_id: self._on_conversation_changed(cid),
                    )
                    conv.messages = messages
                    self._conversations[conversation_id] = conv
                    return conv

        conv = Conversation(
            system_prompt=self.system_prompt,
            conversation_id=conversation_id,
            on_change=lambda cid=conversation_id: self._on_conversation_changed(cid),
        )
        self._conversations[conversation_id] = conv
        return conv

    def _on_conversation_changed(self, conversation_id: str) -> None:
        if conversation_id in self._conversations:
            self._save_conversation(self._conversations[conversation_id])

    def has(self, conversation_id: str) -> bool:
        if conversation_id in self._conversations:
            return True
        if self.db_path is not None:
            with self._get_connection() as conn:
                row = conn.execute(
                    "SELECT 1 FROM conversations WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()
                return row is not None
        return False

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(limit, 200))
        if self.db_path is not None:
            with self._get_connection() as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    """
                    SELECT conversation_id, title, created_at, updated_at, messages_json
                    FROM conversations
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
                results = []
                for row in rows:
                    try:
                        msgs = json.loads(row["messages_json"])
                        count = len(msgs)
                    except Exception:
                        count = 0
                    results.append(
                        {
                            "conversation_id": row["conversation_id"],
                            "title": row["title"],
                            "created_at": row["created_at"],
                            "updated_at": row["updated_at"],
                            "message_count": count,
                        }
                    )
                return results

        items = sorted(
            self._conversations.values(),
            key=lambda c: c.updated_at,
            reverse=True,
        )[:safe_limit]
        return [
            {
                "conversation_id": c.conversation_id,
                "title": c.title or "New Conversation",
                "created_at": c.created_at,
                "updated_at": c.updated_at,
                "message_count": len(c.messages),
            }
            for c in items
        ]

    def rename_conversation(self, conversation_id: str, new_title: str) -> bool:
        trimmed = new_title.strip()
        if not trimmed:
            return False
        conv = self.get(conversation_id)
        conv.title = trimmed
        conv.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_conversation(conv)
        return True

    def delete_conversation(self, conversation_id: str) -> bool:
        found = False
        if conversation_id in self._conversations:
            del self._conversations[conversation_id]
            found = True
        if self.db_path is not None:
            with self._get_connection() as conn:
                cur = conn.execute(
                    "DELETE FROM conversations WHERE conversation_id = ?",
                    (conversation_id,),
                )
                if cur.rowcount > 0:
                    found = True
        return found

    def clear(self, conversation_id: str | None = None) -> None:
        if conversation_id is None:
            self._conversations.clear()
            if self.db_path is not None:
                with self._get_connection() as conn:
                    conn.execute("DELETE FROM conversations")
        else:
            if conversation_id in self._conversations:
                self._conversations[conversation_id].clear()
            if self.db_path is not None:
                with self._get_connection() as conn:
                    conn.execute(
                        "DELETE FROM conversations WHERE conversation_id = ?",
                        (conversation_id,),
                    )


_DEFAULT_DB_PATH = (
    Path(__file__).resolve().parent.parent
    / ".lita"
    / "history.db"
)
default_conversation_store = ConversationStore(db_path=_DEFAULT_DB_PATH)