import sqlite3
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
from datetime import datetime
from typing import Iterator

import ollama


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MEMORY_DB = PROJECT_ROOT / "memory" / "lita_memory.db"

EMBEDDING_MODEL = os.getenv("LITA_EMBED_MODEL", "nomic-embed-text")


class Memory:
    def __init__(self):
        self.db_path = MEMORY_DB
        self._initialize_database()

    def _connect(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a transaction connection and close it afterwards."""
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize_database(self):
        with self._connection() as connection:

            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    embedding TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

            connection.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_memories_category
                ON memories(category)
                """
            )

            # Existing databases created by the previous version
            # will not have the embedding column.
            columns = connection.execute(
                "PRAGMA table_info(memories)"
            ).fetchall()

            column_names = {column["name"] for column in columns}

            if "embedding" not in column_names:
                connection.execute(
                    "ALTER TABLE memories ADD COLUMN embedding TEXT"
                )

            connection.commit()

    @staticmethod
    def _normalize(text: str) -> str:
        return " ".join(text.lower().strip().split())

    def _create_embedding(self, text: str) -> list[float]:
        response = ollama.embed(
            model=EMBEDDING_MODEL,
            input=text,
        )

        return response["embeddings"][0]

    @staticmethod
    def _cosine_similarity(
        vector_a: list[float],
        vector_b: list[float],
    ) -> float:

        if len(vector_a) != len(vector_b):
            return 0.0

        dot_product = sum(
            a * b
            for a, b in zip(vector_a, vector_b)
        )

        magnitude_a = math.sqrt(
            sum(a * a for a in vector_a)
        )

        magnitude_b = math.sqrt(
            sum(b * b for b in vector_b)
        )

        if magnitude_a == 0 or magnitude_b == 0:
            return 0.0

        return dot_product / (magnitude_a * magnitude_b)

    def save(
        self,
        content: str,
        category: str = "general",
    ) -> str:

        content = content.strip()
        category = category.strip().lower() or "general"

        if not content:
            return "Memory cannot be empty."

        normalized = self._normalize(content)

        with self._connection() as connection:

            rows = connection.execute(
                """
                SELECT id, content, category
                FROM memories
                """
            ).fetchall()

            for row in rows:

                if self._normalize(row["content"]) == normalized:

                    now = datetime.now().isoformat(
                        timespec="seconds"
                    )

                    embedding = self._create_embedding(
                        content
                    )

                    connection.execute(
                        """
                        UPDATE memories
                        SET category = ?,
                            embedding = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            category,
                            json.dumps(embedding),
                            now,
                            row["id"],
                        ),
                    )

                    connection.commit()

                    return (
                        f"Memory already existed. "
                        f"Existing memory #{row['id']} "
                        f"was updated."
                    )

            embedding = self._create_embedding(content)

            now = datetime.now().isoformat(
                timespec="seconds"
            )

            cursor = connection.execute(
                """
                INSERT INTO memories
                (
                    content,
                    category,
                    embedding,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    content,
                    category,
                    json.dumps(embedding),
                    now,
                    now,
                ),
            )

            connection.commit()

            return (
                f"Memory saved successfully "
                f"as #{cursor.lastrowid}."
            )

    def search(
        self,
        query: str,
        limit: int = 10,
    ) -> list[dict]:

        query = query.strip()

        if not query:
            return []

        query_embedding = self._create_embedding(query)

        with self._connection() as connection:

            rows = connection.execute(
                """
                SELECT
                    id,
                    content,
                    category,
                    embedding,
                    created_at,
                    updated_at
                FROM memories
                WHERE embedding IS NOT NULL
                """
            ).fetchall()

        scored_results = []

        for row in rows:

            try:
                memory_embedding = json.loads(
                    row["embedding"]
                )

                similarity = self._cosine_similarity(
                    query_embedding,
                    memory_embedding,
                )

                scored_results.append(
                    {
                        "id": row["id"],
                        "content": row["content"],
                        "category": row["category"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "similarity": similarity,
                    }
                )

            except (json.JSONDecodeError, TypeError):
                continue

        scored_results.sort(
            key=lambda item: item["similarity"],
            reverse=True,
        )

        return scored_results[:limit]

    def get_recent(
        self,
        limit: int = 10,
    ) -> list[dict]:

        with self._connection() as connection:

            rows = connection.execute(
                """
                SELECT
                    id,
                    content,
                    category,
                    created_at,
                    updated_at
                FROM memories
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        return [dict(row) for row in rows]

    def update(
        self,
        memory_id: int,
        content: str,
        category: str = "general",
    ) -> str:

        content = content.strip()
        category = category.strip().lower() or "general"

        if not content:
            return "Memory cannot be empty."

        embedding = self._create_embedding(content)

        now = datetime.now().isoformat(
            timespec="seconds"
        )

        with self._connection() as connection:

            cursor = connection.execute(
                """
                UPDATE memories
                SET content = ?,
                    category = ?,
                    embedding = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    content,
                    category,
                    json.dumps(embedding),
                    now,
                    memory_id,
                ),
            )

            connection.commit()

        if cursor.rowcount == 0:
            return f"Memory #{memory_id} was not found."

        return (
            f"Memory #{memory_id} "
            f"updated successfully."
        )

    def delete(
        self,
        memory_id: int,
    ) -> str:

        with self._connection() as connection:

            cursor = connection.execute(
                """
                DELETE FROM memories
                WHERE id = ?
                """,
                (memory_id,),
            )

            connection.commit()

        if cursor.rowcount == 0:
            return f"Memory #{memory_id} was not found."

        return (
            f"Memory #{memory_id} "
            f"deleted successfully."
        )

    def clear(self) -> str:

        with self._connection() as connection:

            connection.execute(
                "DELETE FROM memories"
            )

            connection.commit()

        return "All memories deleted."

    def count(self) -> int:

        with self._connection() as connection:

            row = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM memories
                """
            ).fetchone()

        return int(row["total"])


memory = Memory()
