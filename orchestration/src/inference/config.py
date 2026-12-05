from __future__ import annotations

import os

LLM_BACKEND = os.getenv("LOKI_LLM_BACKEND", "llamacpp").strip().lower()
MODEL_PATH = os.getenv("LOKI_MODEL_PATH", "")
MLX_MODEL_PATH = os.getenv("LOKI_MLX_MODEL_PATH", MODEL_PATH)
MMPROJ_PATH = os.getenv("LOKI_MMPROJ_PATH", "")
DRAFT_MODEL_PATH = os.getenv("LOKI_DRAFT_MODEL_PATH", "")
LORA_ADAPTER_PATH = os.getenv("LOKI_LORA_PATH", "")

SPECULATIVE_MODE = os.getenv("LOKI_SPECULATIVE_MODE", "none" if not DRAFT_MODEL_PATH else "draft_model")
PROMPT_LOOKUP_NGRAM = int(os.getenv("LOKI_PROMPT_LOOKUP_NGRAM", "2"))
PROMPT_LOOKUP_NUM_PRED = int(os.getenv("LOKI_PROMPT_LOOKUP_NUM_PRED", "10"))
N_CTX = int(os.getenv("LOKI_N_CTX", "4096"))
N_GPU_LAYERS = int(os.getenv("LOKI_N_GPU_LAYERS", "-1"))
N_BATCH = int(os.getenv("LOKI_N_BATCH", "512"))
KV_CACHE_TYPE = int(os.getenv("LOKI_KV_TYPE", "8"))
CHAT_FORMAT = os.getenv("LOKI_CHAT_FORMAT", "auto")
PROMPT_CACHE_MB = int(os.getenv("LOKI_PROMPT_CACHE_MB", "512"))
USE_MLOCK = os.getenv("LOKI_MLOCK", "1") in ("1", "true", "True")
PROMPT_COMPRESSION_ENABLED = os.getenv("LOKI_PROMPT_COMPRESSION", "0") in ("1", "true", "True")
TERSE_SYSTEM_ENABLED = os.getenv("LOKI_TERSE_SYSTEM", "0") in ("1", "true", "True")
SPECULATIVE_UI_GATE = os.getenv("LOKI_SPECULATIVE_UI_GATE", "1") in ("1", "true", "True")

EMBED_MODEL = os.getenv("LOKI_EMBED_MODEL", "google/embeddinggemma-300m")
EMBED_ONNX_PATH = os.getenv("LOKI_EMBED_ONNX_PATH", "").strip()
EMBED_DIM = int(os.getenv("LOKI_EMBED_DIM", "256"))
