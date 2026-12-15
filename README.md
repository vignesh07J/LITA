# LITA — Local Intelligence & Technical Assistant

**Status: 🚧 Work in progress.** LITA currently reads project files and makes small edits on command. More features are being built.

LITA is a fully local AI coding assistant powered by Ollama (`qwen3:8b` and `nomic-embed-text`) with a FastAPI WebSocket backend and a React web interface. It runs completely on your own machine with no external API keys, inspecting workspace files, proposing small edits for your approval, and running local tests.

## Features

- **Workspace-scoped file operations**: Lists, indexes, reads, creates, edits, and deletes files strictly inside `workspace/` with automatic backups.
- **Explicit approval gates**: File mutations and terminal test runs require your explicit approval in the UI before executing.
- **Scoped test validation**: Runs Python syntax checks and `unittest` targets to verify changes before reporting completion.
- **Fully local & private**: No cloud API keys or external LLM calls; runs locally with GPU acceleration via Ollama.
- **Long-term memory & history**: SQLite-backed conversation history and local vector similarity search using `nomic-embed-text`.

## Tech Stack

- **Language & Runtime**: Python (3.11+, developed on 3.13)
- **Local LLM & Embeddings**: Ollama (`qwen3:8b`, `nomic-embed-text`)
- **Backend API**: FastAPI, Uvicorn, WebSockets, SQLite
- **Frontend UI**: React 18, TypeScript, Vite, Tailwind CSS (`lita-ui/`)

## Prerequisites

1. **Python 3.11+** (tested with Python 3.13)
2. **Node.js 18+ and npm** (for `lita-ui`)
3. **Ollama** installed and available ([ollama.com](https://ollama.com))
4. Pull the required local models:

```bash
ollama pull qwen3:8b
ollama pull nomic-embed-text
```

## Installation

1. **Clone the repository**:

```bash
git clone https://github.com/vignesh07J/LITA.git
cd LITA
```

2. **Create and activate a Python virtual environment**:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

*(On macOS/Linux: `source .venv/bin/activate`)*

3. **Install frontend dependencies**:

```bash
cd lita-ui
npm install
cd ..
```

4. **(Optional) Configure environment variables**:

Copy `.env.example` if you want to override defaults (`LITA_MODEL`, `LITA_EMBED_MODEL`, or `VITE_API_URL`):

```bash
cp .env.example .env
```

Note: `core/config.py` and `memory/memory.py` read process environment variables directly (`LITA_MODEL`, `LITA_EMBED_MODEL`), and Vite reads `lita-ui/.env` (`VITE_API_URL`). Defaults work out of the box without creating `.env`.

## Usage

### Option 1: One-Command Launcher (Windows PowerShell)

Starts Ollama (if not already running), the FastAPI server on port `8000`, and the React UI on port `1420`:

```powershell
.\dev.ps1
```

Open `http://localhost:1420` in your browser.

### Option 2: Manual Startup

1. Start Ollama: `ollama serve`
2. Start the backend:
   ```bash
   python -m uvicorn server.app:app --host 127.0.0.1 --port 8000
   ```
3. Start the frontend:
   ```bash
   cd lita-ui
   npm run dev
   ```

### Option 3: CLI Mode (V3 Agent Runtime)

```bash
python main_agent_v3.py
```

## Running Tests

```bash
python -m unittest discover -s tests -p "test_*.py"
```

## Project Structure

```text
LITA/
├── agent/          # V3 runtime, planner, capability router, requirement parser, recovery
├── core/           # Config, conversation persistence, prompt normalization, providers
├── llm/            # Ollama provider wrapper and action contracts
├── lita-ui/        # React + Vite + TypeScript web interface
├── memory/         # Local SQLite + Ollama embedding memory store
├── project/        # Workspace file discovery, inspection, and lexical code index
├── research/       # Controlled DuckDuckGo search gateway
├── security/       # Workspace path sandboxing, approval resolver, JSONL audit log
├── server/         # FastAPI REST + WebSocket server
├── tests/          # Python unittest suite
├── tools/          # File, terminal, code retrieval, Git, and web tools
├── validation/     # Python compile and scoped unittest validation engine
├── ui/             # Legacy PySide6 desktop UI
├── dev.ps1         # Windows one-command dev launcher
├── main_agent_v3.py# Interactive CLI entrypoint
├── requirements.txt
└── .env.example
```

## Current Status & Roadmap

**Done**:
- [x] Local LLM chat and planning via Ollama (`qwen3:8b`) with no external API keys
- [x] Workspace-scoped file listing, reading, and small file edits behind explicit user approval
- [x] Scoped Python syntax checks and `unittest` execution inside `workspace/`
- [x] FastAPI WebSocket backend, React web UI (`lita-ui/`), and SQLite conversation history

**Planned**:
- [ ] Stronger multi-file editing and broader language test runners
- [ ] Tighter integration of web research and long-term memory (`nomic-embed-text`) tools into the V3 tool registry
- [ ] Unified CLI entrypoints and packaging

## Author

**Vignesh J** — [github.com/vignesh07J](https://github.com/vignesh07J)

## License

Licensed under the [MIT License](LICENSE).
