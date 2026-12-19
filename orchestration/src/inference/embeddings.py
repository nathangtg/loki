from __future__ import annotations

import gc
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from src.inference import sidecar_client
from src.inference.config import EMBED_DIM, EMBED_GGUF_PATH, EMBED_MODEL, EMBED_ONNX_PATH, INFER_MODE
from src.inference.embedding_artifacts import resolve_model_file
from src.runtime_memory import is_constrained
from src.runtime_policy import OfflinePolicyError, strict_offline

LOGGER = logging.getLogger(__name__)

_EMBED_MODEL = EMBED_MODEL
_EMBED_GGUF_PATH = EMBED_GGUF_PATH
_EMBED_ONNX_PATH = EMBED_ONNX_PATH
_EMBED_DIM = EMBED_DIM

# EmbeddingGemma's sentence-transformers prompts (config_sentence_transformers.json).
_QUERY_PROMPT = "task: search result | query: "
_DOCUMENT_PROMPT = "title: none | text: "
_GGUF_CONTEXT_TOKENS = 512
# Conservative character cap (~4 chars/token) so inputs fit the worker's 512-token window.
_SIDECAR_MAX_CHARS = 1800

_embedding_model = None
_embedding_lock = threading.Lock()
_last_used_monotonic: float | None = None
_QUERY_VEC_CACHE: OrderedDict[str, list[float]] = OrderedDict()
_DOC_VEC_CACHE: OrderedDict[str, Any] = OrderedDict()
_QUERY_CACHE_MAX = 128
_DOC_CACHE_MAX = 512


class _OnnxEmbeddingBackend:
    def __init__(self, model_dir: str) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model_path = Path(model_dir)
        onnx_file = model_path / "model.onnx"
        if not onnx_file.is_file():
            candidates = list(model_path.glob("*.onnx"))
            if not candidates:
                raise FileNotFoundError(f"No .onnx file found in {model_dir}")
            onnx_file = candidates[0]

        tok_file = model_path / "tokenizer.json"
        if not tok_file.is_file():
            raise FileNotFoundError(f"tokenizer.json not found in {model_dir}")

        self._tokenizer = Tokenizer.from_file(str(tok_file))
        self._tokenizer.enable_padding()
        self._tokenizer.enable_truncation(max_length=512)
        self._session = ort.InferenceSession(str(onnx_file), providers=["CPUExecutionProvider"])
        self._input_names = {inp.name for inp in self._session.get_inputs()}

    def _encode_batch(self, texts: list[str]) -> Any:
        import numpy as np

        encodings = self._tokenizer.encode_batch(texts)
        input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)
        feeds: dict[str, Any] = {"input_ids": input_ids}
        if "attention_mask" in self._input_names:
            feeds["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids)

        outputs = self._session.run(None, feeds)
        arr = np.asarray(outputs[0], dtype=np.float32)
        if arr.ndim == 3:
            mask = attention_mask[..., None].astype(np.float32)
            denom = np.clip(mask.sum(axis=1), a_min=1e-9, a_max=None)
            arr = (arr * mask).sum(axis=1) / denom
        return arr

    def encode_query(self, text: str) -> Any:
        return self._encode_batch([text])[0]

    def encode_document(self, texts: Any, batch_size: int = 32, convert_to_numpy: bool = True) -> Any:
        import numpy as np

        if isinstance(texts, str):
            return self._encode_batch([texts])[0]
        chunks = [self._encode_batch(texts[i : i + batch_size]) for i in range(0, len(texts), batch_size)]
        return np.concatenate(chunks, axis=0) if chunks else np.empty((0, _EMBED_DIM), dtype=np.float32)


class _LlamaCppEmbeddingBackend:
    """EmbeddingGemma through the bundled llama.cpp (gemma-embedding arch), so no torch is loaded."""

    def __init__(self, model_path: str) -> None:
        from llama_cpp import Llama

        self._llm = Llama(
            model_path=model_path,
            embedding=True,
            n_ctx=_GGUF_CONTEXT_TOKENS,
            n_batch=_GGUF_CONTEXT_TOKENS,
            n_ubatch=_GGUF_CONTEXT_TOKENS,
            n_gpu_layers=-1,
            use_mmap=True,
            use_mlock=False,
            verbose=False,
        )

    def _encode(self, texts: list[str]) -> Any:
        import numpy as np

        return np.asarray(self._llm.embed(texts, normalize=False, truncate=True), dtype=np.float32)

    def encode_query(self, text: str) -> Any:
        return self._encode([_QUERY_PROMPT + text])[0]

    def encode_document(self, texts: Any, batch_size: int = 32, convert_to_numpy: bool = True) -> Any:
        import numpy as np

        if isinstance(texts, str):
            return self._encode([_DOCUMENT_PROMPT + texts])[0]
        prompted = [_DOCUMENT_PROMPT + t for t in texts]
        chunks = [self._encode(prompted[i : i + batch_size]) for i in range(0, len(prompted), batch_size)]
        return np.concatenate(chunks, axis=0) if chunks else np.empty((0, _EMBED_DIM), dtype=np.float32)


class _SidecarEmbeddingBackend(_LlamaCppEmbeddingBackend):
    """EmbeddingGemma in a loki-runtime worker; the process starts on first use and exits when evicted."""

    def __init__(self, model_path: str) -> None:
        self._spec = sidecar_client.worker_spec(
            model_path, n_ctx=_GGUF_CONTEXT_TOKENS, n_gpu_layers=-1, n_batch=_GGUF_CONTEXT_TOKENS
        )

    def _encode(self, texts: list[str]) -> Any:
        import numpy as np

        # The worker rejects inputs past its context window instead of truncating like llama-cpp-python does.
        clipped = [t[:_SIDECAR_MAX_CHARS] for t in texts]
        return np.asarray(sidecar_client.embed(clipped, spec=self._spec), dtype=np.float32)

    def close(self) -> None:
        try:
            sidecar_client.evict(["embeddings"])
        except sidecar_client.SidecarBusy:
            pass
        except sidecar_client.SidecarUnavailable:
            pass


def _gguf_model_path() -> str:
    if _EMBED_GGUF_PATH:
        return _EMBED_GGUF_PATH
    default = resolve_model_file()
    return str(default) if default.is_file() else ""


def _apply_mrl(vec: Any) -> Any:
    # Matryoshka Representation Learning: truncate to _EMBED_DIM, then L2-normalize.
    import numpy as np

    arr = np.asarray(vec, dtype=np.float32)
    if arr.ndim == 1:
        if arr.shape[0] > _EMBED_DIM:
            arr = arr[:_EMBED_DIM]
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm > 0 else arr
    if arr.shape[1] > _EMBED_DIM:
        arr = arr[:, :_EMBED_DIM]
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    return arr / norms


def _touch() -> None:
    global _last_used_monotonic
    _last_used_monotonic = time.monotonic()


def last_used_monotonic() -> float | None:
    return _last_used_monotonic


def is_embedding_loaded() -> bool:
    return _embedding_model is not None


def unload_embedding_model() -> bool:
    """Drops the resident embedding backend; the next embed call reloads it lazily."""
    global _embedding_model
    with _embedding_lock:
        model, _embedding_model = _embedding_model, None
    if model is None:
        return False
    close = getattr(model, "close", None)
    if close is not None:
        try:
            close()
        except Exception as exc:
            LOGGER.warning("embeddings: closing the backend failed: %s", exc)
    del model
    gc.collect()
    LOGGER.info("Embedding model unloaded")
    return True


def get_embedding_model():
    _touch()
    if strict_offline():
        raise OfflinePolicyError("Strict offline mode uses lexical ranking instead of optional embedding models.")
    global _embedding_model
    if _embedding_model is not None:
        return _embedding_model

    with _embedding_lock:
        if _embedding_model is not None:
            return _embedding_model
        gguf_path = _gguf_model_path()
        if gguf_path and INFER_MODE == "sidecar":
            LOGGER.info("Using GGUF embedding model %s via the loki-runtime sidecar (dim=%d)", gguf_path, _EMBED_DIM)
            _embedding_model = _SidecarEmbeddingBackend(gguf_path)
        elif gguf_path:
            LOGGER.info("Loading GGUF embedding model from %s via llama.cpp (dim=%d) ...", gguf_path, _EMBED_DIM)
            _embedding_model = _LlamaCppEmbeddingBackend(gguf_path)
        elif _EMBED_ONNX_PATH:
            LOGGER.info("Loading ONNX embedding model from %s (dim=%d) ...", _EMBED_ONNX_PATH, _EMBED_DIM)
            _embedding_model = _OnnxEmbeddingBackend(_EMBED_ONNX_PATH)
        elif is_constrained():
            # torch + fp32 EmbeddingGemma is ~1.5 GB; callers fall back to lexical ranking.
            raise RuntimeError(
                "Dense embeddings on the 8 GB memory profile need the GGUF backend. Run `make embeddings-gguf`."
            )
        else:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                LOGGER.warning(
                    "embeddings: sentence-transformers is not installed; the torch embedding backend "
                    "needs the optional `torch-extras` group (run `make setup-full`)."
                )
                raise RuntimeError(
                    "sentence-transformers backend unavailable; run `make setup-full` to install torch-extras."
                ) from exc

            LOGGER.info("Loading embedding model %s (dim=%d) ...", _EMBED_MODEL, _EMBED_DIM)
            _embedding_model = SentenceTransformer(_EMBED_MODEL)
        LOGGER.info("Embedding model loaded (dim=%d)", _EMBED_DIM)
    return _embedding_model


def embed_query(text: str, use_cache: bool = True) -> list[float]:
    if use_cache and text in _QUERY_VEC_CACHE:
        _QUERY_VEC_CACHE.move_to_end(text)
        return _QUERY_VEC_CACHE[text]

    model = get_embedding_model()
    vec: Any = _apply_mrl(model.encode_query(text))
    out = [float(x) for x in (vec.tolist() if hasattr(vec, "tolist") else vec)]
    if use_cache and text:
        _QUERY_VEC_CACHE[text] = out
        if len(_QUERY_VEC_CACHE) > _QUERY_CACHE_MAX:
            _QUERY_VEC_CACHE.popitem(last=False)
    return out


def embed_document(text: str, use_cache: bool = True) -> list[float]:
    if use_cache and text in _DOC_VEC_CACHE:
        _DOC_VEC_CACHE.move_to_end(text)
        cached = _DOC_VEC_CACHE[text]
        return [float(x) for x in (cached.tolist() if hasattr(cached, "tolist") else cached)]

    model = get_embedding_model()
    vec: Any = _apply_mrl(model.encode_document(text))
    out = [float(x) for x in (vec.tolist() if hasattr(vec, "tolist") else vec)]
    if use_cache and text:
        import numpy as np

        _DOC_VEC_CACHE[text] = np.asarray(out, dtype=np.float32)
        if len(_DOC_VEC_CACHE) > _DOC_CACHE_MAX:
            _DOC_VEC_CACHE.popitem(last=False)
    return out


def embed_documents(texts: list[str], batch_size: int = 32, use_cache: bool = True) -> Any:
    import numpy as np

    if not texts:
        return np.empty((0, _EMBED_DIM), dtype=np.float32)

    if not use_cache:
        model = get_embedding_model()
        if hasattr(model, "encode_document"):
            return _apply_mrl(model.encode_document(texts, batch_size=batch_size, convert_to_numpy=True))
        return _apply_mrl(model.encode(texts, batch_size=batch_size, convert_to_numpy=True))

    missing_texts: list[str] = []
    missing_set: set[str] = set()
    for t in texts:
        if t in _DOC_VEC_CACHE:
            _DOC_VEC_CACHE.move_to_end(t)
        elif t not in missing_set:
            missing_set.add(t)
            missing_texts.append(t)

    if missing_texts:
        model = get_embedding_model()
        if hasattr(model, "encode_document"):
            new_vecs = _apply_mrl(model.encode_document(missing_texts, batch_size=batch_size, convert_to_numpy=True))
        else:
            new_vecs = _apply_mrl(model.encode(missing_texts, batch_size=batch_size, convert_to_numpy=True))
        new_vecs = np.asarray(new_vecs, dtype=np.float32)
        for t, v in zip(missing_texts, new_vecs):
            _DOC_VEC_CACHE[t] = v
            if len(_DOC_VEC_CACHE) > _DOC_CACHE_MAX:
                _DOC_VEC_CACHE.popitem(last=False)

    return np.stack([_DOC_VEC_CACHE[t] for t in texts], axis=0)
