from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from starlette.testclient import TestClient

from core.conversation import Conversation, ConversationStore
from server.app import app, default_conversation_store


class ConversationUnitTests(unittest.TestCase):
    def test_conversation_initialization_and_auto_title(self) -> None:
        conv = Conversation(conversation_id="conv-123")
        self.assertEqual(conv.conversation_id, "conv-123")
        self.assertEqual(conv.title, "")
        self.assertEqual(conv.message_count(), 0)

        conv.add_user_message("How do I parse a JSON file in Python?")
        self.assertEqual(conv.title, "How do I parse a JSON file in Python?")
        self.assertEqual(conv.message_count(), 1)

        conv.add_assistant_message("You can use the built-in json module.")
        self.assertEqual(conv.message_count(), 2)

    def test_conversation_title_truncates_long_first_message(self) -> None:
        conv = Conversation(conversation_id="conv-long")
        long_prompt = "A" * 80
        conv.add_user_message(long_prompt)
        self.assertEqual(len(conv.title), 50)
        self.assertTrue(conv.title.endswith("..."))

    def test_conversation_rollback_last_user_message(self) -> None:
        conv = Conversation(conversation_id="conv-rollback")
        conv.add_user_message("First question")
        conv.add_assistant_message("First answer")
        conv.add_user_message("Second question that fails")
        self.assertEqual(conv.message_count(), 3)

        conv.rollback_last_user_message()
        self.assertEqual(conv.message_count(), 2)
        self.assertEqual(conv.messages[-1]["role"], "assistant")

        # Rollback does nothing if last message is assistant
        conv.rollback_last_user_message()
        self.assertEqual(conv.message_count(), 2)


class PersistentConversationStoreTests(unittest.TestCase):
    def test_in_memory_store_operations(self) -> None:
        store = ConversationStore(db_path=None)
        conv1 = store.get("conv-1")
        conv1.add_user_message("Hello from conv 1")
        conv1.add_assistant_message("Hi there 1")

        conv2 = store.get("conv-2")
        conv2.add_user_message("Hello from conv 2")

        self.assertTrue(store.has("conv-1"))
        self.assertTrue(store.has("conv-2"))
        self.assertFalse(store.has("conv-3"))

        # Verify isolation
        self.assertEqual(store.get("conv-1").message_count(), 2)
        self.assertEqual(store.get("conv-2").message_count(), 1)

        # List conversations
        summaries = store.list_conversations()
        self.assertEqual(len(summaries), 2)
        conv_ids = [s["conversation_id"] for s in summaries]
        self.assertIn("conv-1", conv_ids)
        self.assertIn("conv-2", conv_ids)

        # Rename
        renamed = store.rename_conversation("conv-1", "Updated Title 1")
        self.assertTrue(renamed)
        self.assertEqual(store.get("conv-1").title, "Updated Title 1")

        # Delete
        deleted = store.delete_conversation("conv-2")
        self.assertTrue(deleted)
        self.assertFalse(store.has("conv-2"))
        self.assertEqual(len(store.list_conversations()), 1)

    def test_sqlite_persistence_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_file = Path(tmp_dir) / "test_history.db"

            # Create store 1 and persist conversations
            store1 = ConversationStore(db_path=db_file)
            c1 = store1.get("persist-1")
            c1.add_user_message("What is DNS?")
            c1.add_assistant_message("DNS translates hostnames to IP addresses.")

            c2 = store1.get("persist-2")
            c2.add_user_message("What is HTTP?")
            c2.add_assistant_message("HTTP is a client-server application layer protocol.")

            # Create store 2 pointing to the exact same SQLite database
            store2 = ConversationStore(db_path=db_file)
            self.assertTrue(store2.has("persist-1"))
            self.assertTrue(store2.has("persist-2"))
            self.assertFalse(store2.has("non-existent"))

            loaded_c1 = store2.get("persist-1")
            self.assertEqual(loaded_c1.title, "What is DNS?")
            self.assertEqual(len(loaded_c1.messages), 2)
            self.assertEqual(loaded_c1.messages[0]["content"], "What is DNS?")
            self.assertEqual(
                loaded_c1.messages[1]["content"],
                "DNS translates hostnames to IP addresses.",
            )

            # Test renaming persistence
            success = store2.rename_conversation("persist-1", "Domain Name System")
            self.assertTrue(success)

            store3 = ConversationStore(db_path=db_file)
            self.assertEqual(store3.get("persist-1").title, "Domain Name System")

            # Test deleting persistence
            deleted = store3.delete_conversation("persist-2")
            self.assertTrue(deleted)

            store4 = ConversationStore(db_path=db_file)
            self.assertFalse(store4.has("persist-2"))
            summaries = store4.list_conversations()
            self.assertEqual(len(summaries), 1)
            self.assertEqual(summaries[0]["conversation_id"], "persist-1")


class ConversationApiEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.test_conv_id = "test-api-conv-id"
        # Seed test conversation in default_conversation_store
        conv = default_conversation_store.get(self.test_conv_id)
        conv.clear()
        conv.add_user_message("API test question")
        conv.add_assistant_message("API test answer")

    def tearDown(self) -> None:
        default_conversation_store.delete_conversation(self.test_conv_id)

    def test_list_conversations_endpoint(self) -> None:
        response = self.client.get("/conversations")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsInstance(data, list)
        found = any(c.get("conversation_id") == self.test_conv_id for c in data)
        self.assertTrue(found)

    def test_get_conversation_endpoint(self) -> None:
        response = self.client.get(f"/conversations/{self.test_conv_id}")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["conversation_id"], self.test_conv_id)
        self.assertEqual(len(data["messages"]), 2)
        self.assertEqual(data["messages"][0]["role"], "user")
        self.assertEqual(data["messages"][0]["content"], "API test question")
        self.assertEqual(data["messages"][1]["role"], "assistant")
        self.assertEqual(data["messages"][1]["content"], "API test answer")

    def test_get_nonexistent_conversation_returns_404(self) -> None:
        response = self.client.get("/conversations/definitely-not-found-id")
        self.assertEqual(response.status_code, 404)

    def test_rename_conversation_endpoint(self) -> None:
        response = self.client.patch(
            f"/conversations/{self.test_conv_id}",
            json={"title": "Renamed API Conv"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["title"], "Renamed API Conv")
        self.assertTrue(data["success"])

        # Check that it took effect
        get_res = self.client.get(f"/conversations/{self.test_conv_id}")
        self.assertEqual(get_res.json()["title"], "Renamed API Conv")

    def test_rename_conversation_empty_title_returns_400(self) -> None:
        response = self.client.patch(
            f"/conversations/{self.test_conv_id}",
            json={"title": "   "},
        )
        self.assertEqual(response.status_code, 400)

    def test_delete_conversation_endpoint(self) -> None:
        del_conv_id = "test-delete-conv-id"
        conv = default_conversation_store.get(del_conv_id)
        conv.add_user_message("To be deleted")

        response = self.client.delete(f"/conversations/{del_conv_id}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["deleted"])

        # Should be 404 now
        get_res = self.client.get(f"/conversations/{del_conv_id}")
        self.assertEqual(get_res.status_code, 404)


if __name__ == "__main__":
    unittest.main()
