"""
Central configuration for FocusLens.
Every tunable in the pipeline lives here so main.py stays readable.
Values can be overridden by a .env file (see .env.example).
"""
import math
import os

from dotenv import load_dotenv

load_dotenv()


def _float_setting(name, default, minimum):
	try:
		value = float(os.getenv(name, str(default)))
	except ValueError:
		return default
	return max(minimum, value) if math.isfinite(value) else default

# --- Capture loop ---
POLL_INTERVAL_SECONDS = _float_setting("POLL_INTERVAL_SECONDS", 5.0, 1.0)
MAX_CHARS_PER_CAPTURE = 4000          # trim huge documents before embedding

# --- Task unification ---
# Cosine similarity above this = "same task", below = new session starts.
SIMILARITY_THRESHOLD = _float_setting("SIMILARITY_THRESHOLD", 0.55, 0.0)
EMBEDDING_MODEL_NAME = "all-MiniLM-L6-v2"   # small, fast, good enough for this use

# --- Local reasoning (Ollama) ---
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/api/generate")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
OLLAMA_TIMEOUT_SECONDS = _float_setting("OLLAMA_TIMEOUT_SECONDS", 60.0, 1.0)
OLLAMA_RETRY_INTERVAL_SECONDS = _float_setting(
	"OLLAMA_RETRY_INTERVAL_SECONDS", 60.0, 10.0
)
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLOUD_MODEL = os.getenv("CLOUD_MODEL", "claude-3-5-sonnet-20240620")

# --- Importance scoring ---
# Weighted sum of novelty + relevance + urgency must clear this to escalate.
IMPORTANCE_THRESHOLD = _float_setting("IMPORTANCE_THRESHOLD", 0.75, 0.0)
REVIEW_THRESHOLD = _float_setting("REVIEW_THRESHOLD", 0.68, 0.0)
IMPORTANCE_WEIGHTS = {"novelty": 0.30, "relevance": 0.20, "urgency": 0.50}

# --- Storage ---
DB_PATH = os.getenv("DB_PATH", "focuslens.db")

# --- Dashboard ---
DASHBOARD_HOST = "127.0.0.1"
DASHBOARD_PORT = 8765
