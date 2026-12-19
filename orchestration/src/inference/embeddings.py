from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from src.inference.config import EMBED_DIM, EMBED_MODEL, EMBED_ONNX_PATH
from src.runtime_policy import OfflinePolicyError, strict_offline

LOGGER = logging.getLogger(__name__)

_EMBED_MODEL = EMBED_MODEL
_EMBED_ONNX_PATH = EMBED_ONNX_PATH
_EMBED_DIM = EMBED_DIM

_embedding_model = None
_embedding_lock = threading.Lock()
_QUERY_VEC_CACHE: OrderedDict[str, list[float]] = OrderedDict()
_DOC_VEC_CACHE: OrderedDict[str, Any] = OrderedDict()
_QUERY_CACHE_MAX = 128
_DOC_CACHE_MAX = 512


class _OnnxEmbeddingBackend:
    """Lightweight ONNX Runtime embedding backend (no PyTorch dependency)."""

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


def _apply_mrl(vec: Any) -> Any:
    """Truncate to _EMBED_DIM (Matryoshka Representation Learning) and L2-normalize."""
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


def get_embedding_model():
    if strict_offline():
        raise OfflinePolicyError("Strict offline mode uses lexical ranking instead of optional embedding models.")
    global _embedding_model
    if _embedding_model is not None:
        return _embedding_model

    with _embedding_lock:
        if _embedding_model is not None:
            return _embedding_model
        if _EMBED_ONNX_PATH:
            LOGGER.info("Loading ONNX embedding model from %s (dim=%d) ...", _EMBED_ONNX_PATH, _EMBED_DIM)
            _embedding_model = _OnnxEmbeddingBackend(_EMBED_ONNX_PATH)
        else:
            from sentence_transformers import SentenceTransformer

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
            new_vecs = _apply_mrl(
                model.encode_document(
                    missing_texts, batch_size=batch_size, convert_to_numpy=True
                )
            )
        else:
            new_vecs = _apply_mrl(
                model.encode(
                    missing_texts, batch_size=batch_size, convert_to_numpy=True
                )
            )
        new_vecs = np.asarray(new_vecs, dtype=np.float32)
        for t, v in zip(missing_texts, new_vecs):
            _DOC_VEC_CACHE[t] = v
            if len(_DOC_VEC_CACHE) > _DOC_CACHE_MAX:
                _DOC_VEC_CACHE.popitem(last=False)

    return np.stack([_DOC_VEC_CACHE[t] for t in texts], axis=0)
