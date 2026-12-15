import os
from pathlib import Path


# ============================================================
# PROJECT
# ============================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = PROJECT_ROOT / "workspace"


# ============================================================
# AI MODEL
# ============================================================

MODEL_NAME = os.getenv("LITA_MODEL", "qwen3:8b")
EMBEDDING_MODEL = os.getenv("LITA_EMBED_MODEL", "nomic-embed-text")

# Context window
CONTEXT_SIZE = 8192

# Keep the model loaded in GPU memory between requests.
KEEP_ALIVE = "10m"


# ============================================================
# RESPONSE MODES
# ============================================================

# Fast mode:
# Best for normal questions, coding help, explanations, etc.
FAST_THINKING = False

# Deep mode will be enabled later for difficult reasoning tasks.
DEEP_THINKING = True


# ============================================================
# CONVERSATION
# ============================================================

# Maximum non-system messages kept in active conversation.
MAX_HISTORY_MESSAGES = 20


# ============================================================
# LITA
# ============================================================

LITA_NAME = "Lita"