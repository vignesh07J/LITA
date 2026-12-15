"""Lightweight, local lexical code index for Lita workspaces."""
from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from security.permissions import WORKSPACE, safe_path

INDEX_VERSION = 1
MAX_INDEXED_FILE_BYTES = 1_000_000
IGNORED_DIRECTORIES = {".git", ".venv", "node_modules", "__pycache__", ".lita", ".lita_backups"}
LANGUAGES = {".py": "python", ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript"}
SYMBOL_PATTERN = re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|const|let|var|interface|type)\s+([A-Za-z_$][\w$]*)", re.MULTILINE)
WORD_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

@dataclass
class IndexedFile:
    path: str
    language: str
    size: int
    mtime_ns: int
    symbols: list[str]

class CodeIndex:
    """Caches parsed metadata; source reads remain workspace-restricted."""
    def __init__(self, cache_path: Path | None = None) -> None:
        self.workspace = Path(WORKSPACE).resolve()
        self.cache_path = cache_path or self.workspace / ".lita" / "code_index.json"
        self.files: dict[str, IndexedFile] = {}
        self._load()

    def refresh(self) -> list[IndexedFile]:
        current: dict[str, IndexedFile] = {}
        for path in self._iter_source_files():
            relative = path.relative_to(self.workspace).as_posix()
            stat = path.stat()
            cached = self.files.get(relative)
            if cached and cached.mtime_ns == stat.st_mtime_ns and cached.size == stat.st_size:
                current[relative] = cached
                continue
            current[relative] = IndexedFile(relative, LANGUAGES[path.suffix.lower()], stat.st_size, stat.st_mtime_ns, self._symbols(relative, path.suffix.lower()))
        self.files = current
        self._save()
        return list(self.files.values())

    def retrieve(self, query: str, max_files: int = 5, max_snippets: int = 3) -> list[dict[str, object]]:
        terms = {term.lower() for term in WORD_PATTERN.findall(query)}
        if not terms:
            return []
        self.refresh()
        maximum_files = max(1, min(int(max_files), 10))
        maximum_snippets = max(1, min(int(max_snippets), 5))
        ranked: list[tuple[int, IndexedFile]] = []
        for item in self.files.values():
            path_terms = set(WORD_PATTERN.findall(item.path.lower()))
            symbol_terms = {symbol.lower() for symbol in item.symbols}
            score = 8 * len(terms & symbol_terms) + 4 * len(terms & path_terms)
            if score:
                ranked.append((score, item))
        ranked.sort(key=lambda entry: (-entry[0], entry[1].path))
        return [self._result(item, score, maximum_snippets) for score, item in ranked[:maximum_files]]

    def _result(self, item: IndexedFile, score: int, max_snippets: int) -> dict[str, object]:
        source = self._read_workspace_file(item.path)
        lines = source.splitlines()
        excerpts = []
        for symbol in item.symbols[:max_snippets]:
            for number, line in enumerate(lines, start=1):
                if re.search(rf"\b{re.escape(symbol)}\b", line):
                    start = max(0, number - 2); end = min(len(lines), number + 4)
                    excerpts.append({"symbol": symbol, "line": number, "content": "\n".join(lines[start:end])[:900]})
                    break
        if not excerpts and lines:
            excerpts.append({"symbol": None, "line": 1, "content": "\n".join(lines[:12])[:900]})
        return {"path": item.path, "language": item.language, "symbols": item.symbols[:20], "score": score, "excerpts": excerpts}

    def _iter_source_files(self) -> Iterable[Path]:
        if not self.workspace.is_dir(): return []
        return (path for path in self.workspace.rglob("*") if path.is_file() and not any(part in IGNORED_DIRECTORIES for part in path.relative_to(self.workspace).parts) and path.suffix.lower() in LANGUAGES and path.stat().st_size <= MAX_INDEXED_FILE_BYTES)

    def _symbols(self, relative: str, suffix: str) -> list[str]:
        source = self._read_workspace_file(relative)
        if suffix == ".py":
            try:
                tree = ast.parse(source)
                symbols = [node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
                if "__main__" in source and "main" not in symbols:
                    symbols.append("main")
                return symbols
            except SyntaxError:
                return []
        return SYMBOL_PATTERN.findall(source)

    def _read_workspace_file(self, relative: str) -> str:
        return safe_path(relative).read_text(encoding="utf-8", errors="replace")

    def _load(self) -> None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if data.get("version") != INDEX_VERSION or data.get("workspace") != str(self.workspace): return
            self.files = {item["path"]: IndexedFile(**item) for item in data.get("files", [])}
        except (OSError, ValueError, TypeError, KeyError):
            self.files = {}

    def _save(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps({"version": INDEX_VERSION, "workspace": str(self.workspace), "files": [asdict(item) for item in self.files.values()]}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

