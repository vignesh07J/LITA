from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.contracts import ApprovalScope, RiskLevel
from agent.registry import build_default_registry
from project.code_index import CodeIndex

class CodeIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        (self.root / "service.py").write_text("class ExpenseService:\n    def add_expense(self, amount):\n        return amount\n", encoding="utf-8")
        (self.root / "ui.ts").write_text("export function renderExpense() { return 'ok'; }\n", encoding="utf-8")
        (self.root / "ignored").mkdir(); (self.root / "node_modules").mkdir(); (self.root / "node_modules" / "skip.js").write_text("export const skip = 1", encoding="utf-8")
        self.cache = self.root.parent / "index-cache.json"
        self.workspace_patch = patch("project.code_index.WORKSPACE", self.root); self.workspace_patch.start()
        self.permission_patch = patch("security.permissions.WORKSPACE", self.root); self.permission_patch.start()
    def tearDown(self): self.permission_patch.stop(); self.workspace_patch.stop(); self.tmp.cleanup()
    def test_default_cache_is_workspace_local_and_excluded(self):
        index = CodeIndex()
        self.assertEqual(
            index.cache_path,
            self.root / ".lita" / "code_index.json",
        )
        index.refresh()
        self.assertTrue(index.cache_path.is_file())
        self.assertNotIn(".lita/code_index.json", index.files)
        self.assertEqual(index.retrieve("code index"), [])
    def test_indexes_symbols_and_ignores_generated_directories(self):
        index = CodeIndex(cache_path=self.cache); files = index.refresh(); paths = {item.path for item in files}
        self.assertEqual(paths, {"service.py", "ui.ts"}); self.assertIn("ExpenseService", index.files["service.py"].symbols); self.assertIn("renderExpense", index.files["ui.ts"].symbols); self.assertTrue(self.cache.exists())
    def test_retrieves_relevant_files_with_limits(self):
        result = CodeIndex(cache_path=self.cache).retrieve("add expense service", max_files=1, max_snippets=1)
        self.assertEqual(len(result), 1); self.assertEqual(result[0]["path"], "service.py"); self.assertLessEqual(len(result[0]["excerpts"]), 1)
    def test_empty_workspace_is_clean(self):
        for path in self.root.iterdir():
            if path.is_file(): path.unlink()
        index = CodeIndex(cache_path=self.cache); self.assertEqual(index.refresh(), []); self.assertEqual(index.retrieve("anything"), [])
    def test_cache_reuses_unchanged_file_metadata(self):
        index = CodeIndex(cache_path=self.cache); first = index.refresh()[0]; second = index.refresh()[0]; self.assertEqual(first.mtime_ns, second.mtime_ns)

class RegistryTests(unittest.TestCase):
    def test_retrieval_tool_is_read_only_and_catalogued(self):
        registry = build_default_registry(); tool = registry.get("retrieve_relevant_code"); self.assertIsNotNone(tool); assert tool is not None
        self.assertEqual(tool.definition.risk, RiskLevel.READ_ONLY); self.assertEqual(tool.definition.approval, ApprovalScope.NONE); self.assertFalse(tool.definition.mutates_workspace)
        catalog = {item["name"]: item for item in registry.planner_catalog()}; self.assertIn("retrieve_relevant_code", catalog)

    def test_retrieve_relevant_code_empty_returns_fallback_guidance(self):
        from tools.code_retrieval import retrieve_relevant_code
        result = retrieve_relevant_code("completely nonexistent symbol or query")
        self.assertIn("No relevant indexed code found", result)
        self.assertIn("Fallback", result)
        self.assertIn("list_files", result)
        self.assertIn("read_file", result)

    def test_main_block_indexed_as_entry_symbol(self):
        tmp = tempfile.TemporaryDirectory()
        root = Path(tmp.name)
        (root / "app.py").write_text("def run(): pass\nif __name__ == '__main__':\n    run()\n", encoding="utf-8")
        cache = root / "cache.json"
        with patch("project.code_index.WORKSPACE", root), patch("security.permissions.WORKSPACE", root):
            index = CodeIndex(cache_path=cache)
            index.refresh()
            self.assertIn("main", index.files["app.py"].symbols)
        tmp.cleanup()

if __name__ == "__main__": unittest.main()

