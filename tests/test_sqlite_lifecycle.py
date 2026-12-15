import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import memory.memory as memory_module
import server.app as server_app


class TrackingConnection:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0
        self.row_factory = None

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closes += 1


class SQLiteConnectionLifecycleTests(unittest.TestCase):
    def test_history_connection_commits_and_closes(self) -> None:
        connection = TrackingConnection()

        with patch.object(server_app.sqlite3, "connect", return_value=connection):
            with server_app._history_connection() as opened:
                self.assertIs(opened, connection)

        self.assertEqual(connection.commits, 1)
        self.assertEqual(connection.rollbacks, 0)
        self.assertEqual(connection.closes, 1)

    def test_history_connection_rolls_back_and_closes_on_error(self) -> None:
        connection = TrackingConnection()

        with patch.object(server_app.sqlite3, "connect", return_value=connection):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                with server_app._history_connection():
                    raise RuntimeError("write failed")

        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.closes, 1)

    def test_memory_connection_rolls_back_and_closes_on_error(self) -> None:
        connection = TrackingConnection()
        memory = memory_module.Memory.__new__(memory_module.Memory)

        with patch.object(memory, "_connect", return_value=connection):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                with memory._connection():
                    raise RuntimeError("write failed")

        self.assertEqual(connection.commits, 0)
        self.assertEqual(connection.rollbacks, 1)
        self.assertEqual(connection.closes, 1)

    def test_history_persistence_works_with_closed_connections(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "history.db"
            with patch.object(server_app, "_HISTORY_DB", database_path):
                server_app._init_history_db()
                record = server_app.TaskRecord(
                    task_id="sqlite-lifecycle-test",
                    task="verify history persistence",
                    status="completed",
                )
                server_app._save_history_record(record)
                loaded = server_app._load_history_detail(record.task_id)

            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["task_id"], record.task_id)
            self.assertEqual(loaded["task"], record.task)


if __name__ == "__main__":
    unittest.main()
