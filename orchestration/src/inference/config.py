from __future__ import annotations

import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from src.paths import STATE_DIR
from src.runtime_memory import is_constrained, memory_profile

LOGGER = logging.getLogger(__name__)

MEMORY_PROFILE = memory_profile()
_CONSTRAINED = is_constrained()

SUPPORTED_LLM_BACKENDS = frozenset({"apple_fm", "llamacpp", "mlx", "ollama"})


def _flag(name: str, default: str) -> bool:
    return os.getenv(name, default) in ("1", "true", "True")


def model_selection_path() -> Path:
    override = os.getenv("LOKI_MODEL_CONFIG_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    return (STATE_DIR or Path.home() / ".config" / "loki") / "model_selection.json"


def load_saved_model_selection() -> dict[str, Any]:
    """Loads persisted user model selection from disk, or returns {} if absent/unreadable."""
    if _flag("LOKI_IGNORE_SAVED_MODEL", "0"):
        return {}
    if "pytest" in sys.modules and not os.getenv("LOKI_MODEL_CONFIG_PATH", "").strip():
        return {}
    path = model_selection_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        LOGGER.warning("Could not read saved model selection at %s: %s", path, exc)
        return {}


def save_model_selection(selection: dict[str, Any]) -> Path:
    """Atomically persists the active LLM selection to disk (0600 permissions)."""
    path = model_selection_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(selection, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".model_selection.", suffix=".tmp", dir=str(path.parent))
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def _resolve_initial_backend(saved: dict[str, Any]) -> str:
    from src.runtime_policy import strict_offline

    raw = str(saved.get("backend") or os.getenv("LOKI_LLM_BACKEND", "auto")).strip().lower()
    if raw in SUPPORTED_LLM_BACKENDS:
        return raw
    if raw != "auto":
        LOGGER.warning("Unknown LOKI_LLM_BACKEND=%r; using auto", raw)

    # Keep unit tests deterministic unless LOKI_LLM_BACKEND=auto is explicitly requested.
    if "pytest" in sys.modules and os.getenv("LOKI_LLM_BACKEND", "").strip().lower() != "auto":
        return "llamacpp"

    if not strict_offline():
        from src.inference import apple_fm

        if apple_fm.probe_apple_fm().get("available"):
            return "apple_fm"
    return "llamacpp"


_SAVED = load_saved_model_selection()

LLM_BACKEND = _resolve_initial_backend(_SAVED)
MODEL_PATH = str(_SAVED.get("model_path") if "model_path" in _SAVED else os.getenv("LOKI_MODEL_PATH", "")).strip()
MLX_MODEL_PATH = str(
    _SAVED.get("mlx_model_path") if "mlx_model_path" in _SAVED else os.getenv("LOKI_MLX_MODEL_PATH", MODEL_PATH)
).strip()
# The 8 GB profile has no room for the vision projector and a second llama context.
_RAW_MMPROJ = str(_SAVED.get("mmproj_path") if "mmproj_path" in _SAVED else os.getenv("LOKI_MMPROJ_PATH", "")).strip()
MMPROJ_PATH = "" if _CONSTRAINED else _RAW_MMPROJ
OLLAMA_HOST = str(_SAVED.get("ollama_host") or os.getenv("LOKI_OLLAMA_HOST", "http://127.0.0.1:11434")).strip()
OLLAMA_MODEL = str(_SAVED.get("ollama_model") if "ollama_model" in _SAVED else os.getenv("LOKI_OLLAMA_MODEL", "")).strip()
OLLAMA_KEEP_ALIVE = os.getenv("LOKI_OLLAMA_KEEP_ALIVE", "5m").strip() or "5m"
DRAFT_MODEL_PATH = os.getenv("LOKI_DRAFT_MODEL_PATH", "")
LORA_ADAPTER_PATH = os.getenv("LOKI_LORA_PATH", "")

SPECULATIVE_MODE = os.getenv("LOKI_SPECULATIVE_MODE", "none" if not DRAFT_MODEL_PATH else "draft_model")
PROMPT_LOOKUP_NGRAM = int(os.getenv("LOKI_PROMPT_LOOKUP_NGRAM", "2"))
PROMPT_LOOKUP_NUM_PRED = int(os.getenv("LOKI_PROMPT_LOOKUP_NUM_PRED", "10"))
N_CTX = int(os.getenv("LOKI_N_CTX", "4096"))
N_GPU_LAYERS = int(os.getenv("LOKI_N_GPU_LAYERS", "-1"))
N_BATCH = int(os.getenv("LOKI_N_BATCH", "256" if _CONSTRAINED else "512"))
KV_CACHE_TYPE = int(os.getenv("LOKI_KV_TYPE", "8"))
CHAT_FORMAT = os.getenv("LOKI_CHAT_FORMAT", "auto")
# llama-cpp-python's LlamaRAMCache copies the full logits buffer on every call; off unless asked for.
PROMPT_CACHE_MB = int(os.getenv("LOKI_PROMPT_CACHE_MB", "0"))
USE_MLOCK = _flag("LOKI_MLOCK", "0" if _CONSTRAINED else "1")
PROMPT_COMPRESSION_ENABLED = not _CONSTRAINED and _flag("LOKI_PROMPT_COMPRESSION", "0")
TERSE_SYSTEM_ENABLED = _flag("LOKI_TERSE_SYSTEM", "0")
SPECULATIVE_UI_GATE = _flag("LOKI_SPECULATIVE_UI_GATE", "1")

INFER_MODE = os.getenv("LOKI_INFER_MODE", "inprocess").strip().lower()
if INFER_MODE not in ("inprocess", "sidecar"):
    LOGGER.warning("Unknown LOKI_INFER_MODE=%r; using inprocess", INFER_MODE)
    INFER_MODE = "inprocess"
INFER_SOCK = os.getenv("LOKI_INFER_SOCK", "~/.loki/run/infer.sock")

EMBED_MODEL = os.getenv("LOKI_EMBED_MODEL", "google/embeddinggemma-300m")
EMBED_GGUF_PATH = os.getenv("LOKI_EMBED_GGUF_PATH", "").strip()
EMBED_ONNX_PATH = os.getenv("LOKI_EMBED_ONNX_PATH", "").strip()
EMBED_DIM = int(os.getenv("LOKI_EMBED_DIM", "256"))


def over_budget_settings() -> list[str]:
    """Explicit settings that defeat the 8 GB profile, for a startup warning."""
    if not _CONSTRAINED:
        return []
    found = []
    if USE_MLOCK:
        found.append("LOKI_MLOCK=1 pins the whole model in RAM")
    if PROMPT_CACHE_MB > 0:
        found.append(f"LOKI_PROMPT_CACHE_MB={PROMPT_CACHE_MB} keeps full logits copies per cached prompt")
    if os.getenv("LOKI_MMPROJ_PATH", "").strip():
        found.append("LOKI_MMPROJ_PATH is ignored (vision is disabled)")
    if _flag("LOKI_PROMPT_COMPRESSION", "0"):
        found.append("LOKI_PROMPT_COMPRESSION is ignored (llmlingua needs ~2 GB)")
    return found


def log_memory_profile() -> None:
    LOGGER.info(
        "Memory profile: %s (mlock=%s, prompt_cache_mb=%d, n_batch=%d, vision=%s)",
        MEMORY_PROFILE,
        USE_MLOCK,
        PROMPT_CACHE_MB,
        N_BATCH,
        "on" if MMPROJ_PATH else "off",
    )
    for issue in over_budget_settings():
        LOGGER.warning("8 GB memory profile: %s", issue)
