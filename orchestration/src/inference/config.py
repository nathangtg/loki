from __future__ import annotations

import logging
import os

from src.runtime_memory import is_constrained, memory_profile

LOGGER = logging.getLogger(__name__)

MEMORY_PROFILE = memory_profile()
_CONSTRAINED = is_constrained()


def _flag(name: str, default: str) -> bool:
    return os.getenv(name, default) in ("1", "true", "True")


LLM_BACKEND = os.getenv("LOKI_LLM_BACKEND", "llamacpp").strip().lower()
MODEL_PATH = os.getenv("LOKI_MODEL_PATH", "")
MLX_MODEL_PATH = os.getenv("LOKI_MLX_MODEL_PATH", MODEL_PATH)
# The 8 GB profile has no room for the vision projector and a second llama context.
MMPROJ_PATH = "" if _CONSTRAINED else os.getenv("LOKI_MMPROJ_PATH", "")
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
