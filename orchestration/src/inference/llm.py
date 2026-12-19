from __future__ import annotations

import base64
import gc
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from src.inference import apple_fm, ollama, sidecar_client, telemetry
from src.inference.config import (
    CHAT_FORMAT,
    DRAFT_MODEL_PATH,
    INFER_MODE,
    KV_CACHE_TYPE,
    LLM_BACKEND,
    LORA_ADAPTER_PATH,
    MLX_MODEL_PATH,
    MMPROJ_PATH,
    MODEL_PATH,
    N_BATCH,
    N_CTX,
    N_GPU_LAYERS,
    OLLAMA_HOST,
    OLLAMA_KEEP_ALIVE,
    OLLAMA_MODEL,
    PROMPT_CACHE_MB,
    PROMPT_LOOKUP_NGRAM,
    PROMPT_LOOKUP_NUM_PRED,
    SPECULATIVE_MODE,
    SUPPORTED_LLM_BACKENDS,
    USE_MLOCK,
)
from src.inference.grammar import (
    GENERIC_JSON_OBJECT_GRAMMAR,
    deterministic_json_prefix,
    get_grammar_text,
    load_grammar,
)
from src.inference.local_artifacts import require_verified_gguf
from src.inference.mlx_grammar import build_mlx_logits_processor
from src.runtime_memory import configure_mlx, is_constrained, release_mlx_cache
from src.runtime_policy import OfflinePolicyError, strict_offline

LOGGER = logging.getLogger(__name__)

_llm_instance = None
_mm_llm_instance = None
_llm_lock = threading.Lock()
# llama.cpp and MLX contexts are not thread-safe; warmup and jobs must not decode concurrently.
_infer_lock = threading.RLock()
_last_used_monotonic: Optional[float] = None
_sidecar_llm_used = False
_ollama_loaded_model: Optional[str] = None


def _multimodal_unavailable(feature: str) -> RuntimeError:
    if is_constrained():
        return RuntimeError(f"{feature} is disabled on the 8 GB memory profile (LOKI_MEMORY_PROFILE=8gb).")
    return RuntimeError(f"{feature} requires LOKI_MMPROJ_PATH to be set (Gemma4ChatHandler with mmproj).")


_mlx_instance: Optional[tuple] = None
_mlx_backend_kind: str = "mlx_lm"
_mlx_prompt_cache: Optional[dict] = None


def _get_mlx_llm() -> tuple:
    if strict_offline():
        raise OfflinePolicyError("Set LOKI_LLM_BACKEND=llamacpp for strict offline mode.")
    global _mlx_instance, _mlx_backend_kind, _mlx_prompt_cache
    if _mlx_instance is not None:
        return _mlx_instance

    with _llm_lock:
        if _mlx_instance is not None:
            return _mlx_instance

        target_path = MLX_MODEL_PATH or MODEL_PATH
        if not target_path:
            raise RuntimeError("LOKI_MLX_MODEL_PATH (or LOKI_MODEL_PATH) is not set for MLX backend.")

        configure_mlx()
        LOGGER.info("llm: loading MLX model %s into Apple Silicon Unified Memory", target_path)
        load_kwargs = {"adapter_path": LORA_ADAPTER_PATH} if LORA_ADAPTER_PATH else {}
        model = None
        tokenizer = None
        try:
            from mlx_lm import load as mlx_load

            model, tokenizer = mlx_load(target_path, **load_kwargs)
            _mlx_backend_kind = "mlx_lm"
        except (ValueError, ImportError) as lm_exc:
            try:
                from mlx_vlm import load as mlx_vlm_load

                LOGGER.info("llm: mlx_lm unsupported (%s), falling back to mlx_vlm", lm_exc)
                model, tokenizer = mlx_vlm_load(target_path, **load_kwargs)
                _mlx_backend_kind = "mlx_vlm"
            except ImportError:
                raise RuntimeError(
                    f"Model {target_path!r} is not supported by mlx_lm ({lm_exc}). "
                    'Install mlx-vlm>=0.7.11 (`uv add "mlx-vlm>=0.7.11"`).'
                ) from lm_exc

        _mlx_instance = (model, tokenizer)
        prompt_cache_obj = None
        if PROMPT_CACHE_MB > 0 and _mlx_backend_kind == "mlx_lm":
            try:
                from mlx_lm.models.cache import make_prompt_cache

                prompt_cache_obj = make_prompt_cache(model)
            except Exception as exc:
                LOGGER.debug("llm: MLX prompt cache init skipped: %s", exc)
        _mlx_prompt_cache = {"prefix_tokens": None, "cache": prompt_cache_obj}
        LOGGER.info("llm: MLX model loaded via %s and resident in-process", _mlx_backend_kind)

    return _mlx_instance


def _common_prefix_len(a: list[int], b: list[int]) -> int:
    limit = min(len(a), len(b))
    i = 0
    while i < limit and a[i] == b[i]:
        i += 1
    return i


def _prepare_mlx_prompt_cache(model: Any, tokenizer: Any, prompt_str: str) -> tuple[Any, Optional[str]]:
    global _mlx_prompt_cache
    if not _mlx_prompt_cache or _mlx_prompt_cache.get("cache") is None:
        return None, None
    if not hasattr(tokenizer, "encode"):
        return None, None

    prompt_tokens = list(tokenizer.encode(prompt_str))
    prev_tokens: list[int] = _mlx_prompt_cache.get("prefix_tokens") or []
    cache_obj = _mlx_prompt_cache["cache"]

    if not prev_tokens:
        _mlx_prompt_cache["prefix_tokens"] = prompt_tokens
        return cache_obj, None

    lcp = _common_prefix_len(prev_tokens, prompt_tokens)
    if lcp == 0:
        try:
            from mlx_lm.models.cache import make_prompt_cache

            cache_obj = make_prompt_cache(model)
            _mlx_prompt_cache["cache"] = cache_obj
            _mlx_prompt_cache["prefix_tokens"] = prompt_tokens
            return cache_obj, None
        except Exception:
            return None, None

    if lcp < len(prev_tokens):
        drop = len(prev_tokens) - lcp
        try:
            from mlx_lm.models.cache import trim_prompt_cache

            trim_prompt_cache(cache_obj, drop)
        except Exception:
            try:
                from mlx_lm.models.cache import make_prompt_cache

                cache_obj = make_prompt_cache(model)
                _mlx_prompt_cache["cache"] = cache_obj
                _mlx_prompt_cache["prefix_tokens"] = prompt_tokens
                return cache_obj, None
            except Exception:
                return None, None

    _mlx_prompt_cache["prefix_tokens"] = prompt_tokens
    if lcp < len(prompt_tokens) and hasattr(tokenizer, "decode"):
        return cache_obj, tokenizer.decode(prompt_tokens[lcp:])
    return cache_obj, None


def _call_llm_mlx(
    chat_messages: list[dict],
    num_predict: int,
    temperature: float,
    json_format: bool,
    grammar: Optional[object],
) -> str:
    model, tokenizer = _get_mlx_llm()
    tok = getattr(tokenizer, "tokenizer", tokenizer)

    if hasattr(tok, "apply_chat_template"):
        prompt_str = tok.apply_chat_template(
            chat_messages,
            tokenize=False,
            add_generation_prompt=True,
        )
    else:
        prompt_str = "\n".join(f"{m['role'].upper()}:\n{m['content']}" for m in chat_messages) + "\nASSISTANT:\n"

    forced_prefix = deterministic_json_prefix(grammar) or ("{" if json_format else "")
    if forced_prefix:
        prompt_str += forced_prefix

    logits_processor = build_mlx_logits_processor(
        tok,
        grammar if grammar is not None else (GENERIC_JSON_OBJECT_GRAMMAR if json_format else None),
        initial_prefix=forced_prefix,
    )

    if _mlx_backend_kind == "mlx_vlm":
        from mlx_vlm import generate as mlx_vlm_generate

        vlm_kwargs: dict[str, Any] = {
            "max_tokens": num_predict,
            "temperature": temperature,
            "verbose": False,
        }
        if logits_processor is not None:
            vlm_kwargs["logits_processors"] = [logits_processor]
        try:
            res = mlx_vlm_generate(model, tokenizer, prompt_str, **vlm_kwargs)
        except TypeError:
            vlm_kwargs.pop("logits_processors", None)
            res = mlx_vlm_generate(model, tokenizer, prompt_str, **vlm_kwargs)
        raw = getattr(res, "text", res)
    else:
        from mlx_lm import generate as mlx_generate

        gen_kwargs: dict = {
            "max_tokens": num_predict,
            "verbose": False,
        }
        if logits_processor is not None:
            gen_kwargs["logits_processors"] = [logits_processor]
        cache_obj, suffix_prompt = _prepare_mlx_prompt_cache(model, tok, prompt_str)
        if cache_obj is not None:
            gen_kwargs["prompt_cache"] = cache_obj
        effective_prompt = suffix_prompt if suffix_prompt is not None else prompt_str

        try:
            from mlx_lm.sample_utils import make_sampler

            gen_kwargs["sampler"] = make_sampler(temp=temperature)
        except ImportError:
            gen_kwargs["temp"] = temperature

        try:
            raw = mlx_generate(model, tok, prompt=effective_prompt, **gen_kwargs)
        except TypeError:
            gen_kwargs.pop("prompt_cache", None)
            gen_kwargs.pop("logits_processors", None)
            raw = mlx_generate(model, tok, prompt=prompt_str, **gen_kwargs)

    text = (forced_prefix + (raw or "")).strip()
    if json_format or grammar is not None:
        parsed = extract_json(text)
        if parsed:
            text = json.dumps(parsed, separators=(",", ":"))
    return text


def _apply_chat_format(kwargs: dict) -> None:
    if CHAT_FORMAT == "gemma":
        LOGGER.warning(
            "llm: LOKI_CHAT_FORMAT=gemma drops system prompts and uses the wrong turn "
            "markers for Gemma 4 — using the GGUF's embedded template instead"
        )
        return
    if CHAT_FORMAT and CHAT_FORMAT != "auto":
        kwargs["chat_format"] = CHAT_FORMAT


def _resolve_model_path() -> str:
    model_path = MODEL_PATH
    if strict_offline():
        if LLM_BACKEND != "llamacpp":
            raise OfflinePolicyError("Set LOKI_LLM_BACKEND=llamacpp for strict offline mode.")
        if LORA_ADAPTER_PATH or SPECULATIVE_MODE == "draft_model":
            raise OfflinePolicyError("Disable LoRA and external draft models in strict offline mode.")
        model_path = require_verified_gguf(MODEL_PATH, "LOKI_MODEL_PATH")
    if not MODEL_PATH:
        raise RuntimeError(
            "LOKI_MODEL_PATH is not set. Point it at a local GGUF file, "
            "e.g. LOKI_MODEL_PATH=/path/to/gemma-4-E2B-it-Q4_K_M.gguf"
        )
    return model_path


def _build_base_llama_kwargs() -> dict:
    model_path = _resolve_model_path()

    kwargs: dict = dict(
        model_path=model_path,
        n_ctx=N_CTX,
        n_gpu_layers=N_GPU_LAYERS,
        n_batch=N_BATCH,
        use_mmap=True,
        use_mlock=USE_MLOCK,
        flash_attn=True,
        type_k=KV_CACHE_TYPE,
        type_v=KV_CACHE_TYPE,
        logits_all=False,
        verbose=False,
    )
    if LORA_ADAPTER_PATH:
        kwargs["lora_path"] = LORA_ADAPTER_PATH
    return kwargs


def _get_llm():
    global _llm_instance
    if _llm_instance is not None:
        return _llm_instance

    with _llm_lock:
        if _llm_instance is not None:
            return _llm_instance

        from llama_cpp import Llama

        kwargs = _build_base_llama_kwargs()
        _apply_chat_format(kwargs)

        if SPECULATIVE_MODE == "draft_model" and DRAFT_MODEL_PATH:
            try:
                from llama_cpp import LlamaDraftModel

                kwargs["draft_model"] = LlamaDraftModel(model_path=DRAFT_MODEL_PATH)
                LOGGER.info("llm: speculative decoding enabled with draft model %s", DRAFT_MODEL_PATH)
            except Exception as exc:
                LOGGER.warning("llm: failed to load draft model, continuing without speculative decoding: %s", exc)
        elif SPECULATIVE_MODE == "prompt_lookup":
            try:
                from llama_cpp.llama_speculative import LlamaPromptLookupDecoding

                kwargs["draft_model"] = LlamaPromptLookupDecoding(
                    max_ngram_size=PROMPT_LOOKUP_NGRAM,
                    num_pred_tokens=PROMPT_LOOKUP_NUM_PRED,
                )
                LOGGER.info(
                    "llm: self-speculative decoding enabled (prompt-lookup, ngram=%d, num_pred=%d)",
                    PROMPT_LOOKUP_NGRAM,
                    PROMPT_LOOKUP_NUM_PRED,
                )
            except Exception as exc:
                LOGGER.warning(
                    "llm: prompt-lookup decoding unavailable, continuing without speculative decoding: %s", exc
                )

        if "draft_model" in kwargs:
            kwargs["logits_all"] = True

        LOGGER.info(
            "llm: loading text GGUF model %s (n_ctx=%d, n_gpu_layers=%d)",
            MODEL_PATH,
            N_CTX,
            N_GPU_LAYERS,
        )
        _llm_instance = Llama(**kwargs)
        if PROMPT_CACHE_MB > 0:
            from llama_cpp.llama_cache import LlamaRAMCache

            _llm_instance.set_cache(LlamaRAMCache(capacity_bytes=PROMPT_CACHE_MB << 20))
            LOGGER.info("llm: LlamaRAMCache enabled (%d MB)", PROMPT_CACHE_MB)
        LOGGER.info("llm: text model loaded and resident in-process")

    return _llm_instance


def _get_mm_llm():
    global _mm_llm_instance
    if _mm_llm_instance is not None:
        return _mm_llm_instance

    projector_path = MMPROJ_PATH
    if strict_offline():
        projector_path = require_verified_gguf(MMPROJ_PATH, "LOKI_MMPROJ_PATH")
    if not (projector_path and os.path.isfile(projector_path)):
        return _get_llm()

    with _llm_lock:
        if _mm_llm_instance is not None:
            return _mm_llm_instance

        from llama_cpp import Llama
        from llama_cpp.llama_chat_format import Gemma4ChatHandler

        kwargs = _build_base_llama_kwargs()
        kwargs["chat_handler"] = Gemma4ChatHandler(
            clip_model_path=projector_path,
            verbose=False,
        )
        LOGGER.info("llm: loading multimodal GGUF handler with mmproj %s", MMPROJ_PATH)
        _mm_llm_instance = Llama(**kwargs)

    return _mm_llm_instance


class LLMBusyError(RuntimeError):
    """Raised when an unload is requested while inference holds the lock."""


def last_used_monotonic() -> Optional[float]:
    return _last_used_monotonic


def is_llm_loaded() -> bool:
    return (
        _sidecar_llm_used
        or _ollama_loaded_model is not None
        or apple_fm.is_loaded()
        or any(inst is not None for inst in (_llm_instance, _mm_llm_instance, _mlx_instance))
    )


def get_active_llm_state() -> dict[str, Any]:
    """Returns a snapshot of the currently configured LLM backend and model."""
    backend = LLM_BACKEND
    if backend == "apple_fm":
        display = "Apple Foundation Model (On-Device)"
    elif backend == "ollama":
        display = OLLAMA_MODEL or "No Ollama model selected"
    elif backend == "mlx":
        target = MLX_MODEL_PATH or MODEL_PATH
        display = Path(target).name if target else "No MLX model selected"
    else:
        display = Path(MODEL_PATH).name if MODEL_PATH else "No local GGUF selected"
    return {
        "backend": backend,
        "model_path": MODEL_PATH,
        "mmproj_path": MMPROJ_PATH,
        "mlx_model_path": MLX_MODEL_PATH,
        "ollama_model": OLLAMA_MODEL,
        "ollama_host": OLLAMA_HOST,
        "display_name": display,
        "loaded": is_llm_loaded(),
    }


def configure_active_llm(
    *,
    backend: str,
    model_path: Optional[str] = None,
    mmproj_path: Optional[str] = None,
    mlx_model_path: Optional[str] = None,
    ollama_model: Optional[str] = None,
    ollama_host: Optional[str] = None,
    wait_s: float = 2.0,
) -> dict[str, Any]:
    """Switches the active LLM backend/model at runtime, evicting any loaded weights first."""
    global LLM_BACKEND, MODEL_PATH, MMPROJ_PATH, MLX_MODEL_PATH, OLLAMA_MODEL, OLLAMA_HOST
    global _llm_instance, _mm_llm_instance, _mlx_instance, _mlx_prompt_cache, _sidecar_llm_used, _ollama_loaded_model

    normalized = backend.strip().lower()
    if normalized not in SUPPORTED_LLM_BACKENDS:
        raise ValueError(f"Unsupported LLM backend: {backend!r}")
    if strict_offline() and normalized != "llamacpp":
        raise OfflinePolicyError("Set LOKI_LLM_BACKEND=llamacpp for strict offline mode.")

    if not _infer_lock.acquire(timeout=max(0.0, wait_s)):
        raise LLMBusyError("Cannot switch models while a request is in progress.")
    try:
        with _llm_lock:
            if INFER_MODE == "sidecar":
                _evict_sidecar_llm()
            if _ollama_loaded_model:
                ollama.unload_model(_ollama_loaded_model, host=OLLAMA_HOST)
            apple_fm.unload()
            _llm_instance = _mm_llm_instance = _mlx_instance = _mlx_prompt_cache = None
            _sidecar_llm_used = False
            _ollama_loaded_model = None

            LLM_BACKEND = normalized
            if model_path is not None:
                MODEL_PATH = model_path.strip()
            if mmproj_path is not None:
                MMPROJ_PATH = "" if is_constrained() else mmproj_path.strip()
            if mlx_model_path is not None:
                MLX_MODEL_PATH = mlx_model_path.strip()
            if ollama_model is not None:
                OLLAMA_MODEL = ollama_model.strip()
            if ollama_host is not None and ollama_host.strip():
                OLLAMA_HOST = ollama.normalize_ollama_host(ollama_host)
    finally:
        _infer_lock.release()

    gc.collect()
    release_mlx_cache()
    state = get_active_llm_state()
    LOGGER.info("llm: switched active backend=%s model=%s", state["backend"], state["display_name"])
    return state


def _evict_sidecar_llm() -> None:
    try:
        sidecar_client.evict(["llm"])
    except sidecar_client.SidecarBusy:
        raise LLMBusyError("LLM worker is serving a request") from None
    except sidecar_client.SidecarUnavailable:
        pass


def _sidecar_worker_spec() -> dict:
    if LORA_ADAPTER_PATH:
        raise RuntimeError("LoRA adapters are not supported in LOKI_INFER_MODE=sidecar yet.")
    return sidecar_client.worker_spec(
        _resolve_model_path(),
        n_ctx=N_CTX,
        n_gpu_layers=N_GPU_LAYERS,
        n_batch=N_BATCH,
        kv_type=KV_CACHE_TYPE,
        mlock=USE_MLOCK,
    )


def _call_llm_sidecar(
    chat_messages: list[dict],
    num_predict: int,
    temperature: float,
    grammar: Optional[object],
) -> str:
    global _sidecar_llm_used
    spec = _sidecar_worker_spec()
    grammar_text = get_grammar_text(grammar) if grammar is not None else ""
    with _infer_lock:
        started = time.perf_counter()
        response = sidecar_client.chat_completion(
            chat_messages,
            spec=spec,
            max_tokens=num_predict,
            temperature=temperature,
            grammar=grammar_text or None,
        )
        _sidecar_llm_used = True
        timings = response.get("telemetry")
        telemetry.record_llm(
            time.perf_counter() - started,
            response.get("usage"),
            perf=None
            if not timings
            else {
                "prefill_ms": timings.get("prompt_eval_ms"),
                "decode_ms": timings.get("eval_ms"),
                "evaluated_prompt_tokens": timings.get("tokens_evaluated"),
                "reused_tokens": timings.get("tokens_cached"),
            },
        )
    choice = response["choices"][0]
    content = (choice["message"].get("content") or "").strip()
    if not content:
        LOGGER.warning("LLM empty response: finish_reason=%s", choice.get("finish_reason"))
    return content


def unload_llm(wait_s: float = 0.0) -> bool:
    """Drops every resident LLM backend; the next call_llm reloads lazily.

    Raises LLMBusyError if an in-flight generation does not release the inference lock within wait_s.
    """
    global _llm_instance, _mm_llm_instance, _mlx_instance, _mlx_prompt_cache, _sidecar_llm_used, _ollama_loaded_model
    if not _infer_lock.acquire(timeout=max(0.0, wait_s)):
        raise LLMBusyError("LLM inference is active")
    try:
        with _llm_lock:
            was_loaded = is_llm_loaded()
            if INFER_MODE == "sidecar":
                _evict_sidecar_llm()
            if _ollama_loaded_model:
                ollama.unload_model(_ollama_loaded_model, host=OLLAMA_HOST)
            apple_fm.unload()
            _llm_instance = _mm_llm_instance = _mlx_instance = _mlx_prompt_cache = None
            _sidecar_llm_used = False
            _ollama_loaded_model = None
    finally:
        _infer_lock.release()
    gc.collect()
    release_mlx_cache()
    if was_loaded:
        LOGGER.info("llm: models unloaded")
    return was_loaded


def reset_kv_cache() -> None:
    for inst in (_llm_instance, _mm_llm_instance):
        if inst is not None:
            try:
                inst.reset()
            except Exception as exc:
                LOGGER.debug("llm: reset_kv_cache failed (non-fatal): %s", exc)


def _reset_llama_perf(llm_obj: object) -> None:
    ctx_wrapper = getattr(llm_obj, "_ctx", None)
    ctx_ptr = getattr(ctx_wrapper, "ctx", None) if ctx_wrapper is not None else None
    if ctx_ptr is None:
        return
    try:
        import llama_cpp

        llama_cpp.llama_perf_context_reset(ctx_ptr)
    except Exception:
        pass


def _read_llama_perf(llm_obj: object) -> Optional[dict]:
    ctx_wrapper = getattr(llm_obj, "_ctx", None)
    ctx_ptr = getattr(ctx_wrapper, "ctx", None) if ctx_wrapper is not None else None
    if ctx_ptr is None:
        return None
    try:
        import llama_cpp

        data = llama_cpp.llama_perf_context(ctx_ptr)
        return {
            "prefill_ms": float(data.t_p_eval_ms),
            "decode_ms": float(data.t_eval_ms),
            "evaluated_prompt_tokens": int(data.n_p_eval),
            "reused_tokens": int(data.n_reused),
        }
    except Exception:
        return None


def _call_llm_apple_fm(
    chat_messages: list[dict],
    num_predict: int,
    temperature: float,
    json_format: bool,
    grammar: Optional[object],
) -> str:
    if strict_offline():
        raise OfflinePolicyError("Set LOKI_LLM_BACKEND=llamacpp for strict offline mode.")
    want_json = json_format or grammar is not None
    with _infer_lock:
        started = time.perf_counter()
        text, usage = apple_fm.chat(
            chat_messages,
            num_predict=num_predict,
            temperature=temperature,
            json_format=want_json,
        )
        telemetry.record_llm(time.perf_counter() - started, usage)
    if want_json and text:
        parsed = extract_json(text)
        if parsed:
            text = json.dumps(parsed, separators=(",", ":"))
    return text


def _call_llm_ollama(
    chat_messages: list[dict],
    num_predict: int,
    temperature: float,
    json_format: bool,
    grammar: Optional[object],
    images: Optional[list[str]],
) -> str:
    global _ollama_loaded_model
    if strict_offline():
        raise OfflinePolicyError("Set LOKI_LLM_BACKEND=llamacpp for strict offline mode.")
    if not OLLAMA_MODEL:
        raise RuntimeError("No Ollama model selected. Choose or pull a model in Settings > Models.")
    want_json = json_format or grammar is not None
    with _infer_lock:
        started = time.perf_counter()
        text, usage = ollama.chat(
            OLLAMA_MODEL,
            chat_messages,
            host=OLLAMA_HOST,
            num_predict=num_predict,
            temperature=temperature,
            num_ctx=N_CTX,
            json_format=want_json,
            images=images,
            keep_alive=OLLAMA_KEEP_ALIVE,
        )
        _ollama_loaded_model = OLLAMA_MODEL
        telemetry.record_llm(time.perf_counter() - started, usage)
    if want_json and text:
        parsed = extract_json(text)
        if parsed:
            text = json.dumps(parsed, separators=(",", ":"))
    return text


def call_llm(
    system: str,
    user: str,
    num_predict: int = 2048,
    images: Optional[list[str]] = None,
    temperature: float = 0.0,
    json_format: bool = False,
    grammar: Optional[object] = None,
    messages: Optional[list[dict]] = None,
) -> str:
    if images and MMPROJ_PATH:
        LOGGER.debug("llm: images param present — multimodal handler will process them")
    elif images and LLM_BACKEND != "ollama":
        LOGGER.debug("llm: images param ignored (no MMPROJ_PATH set)")

    global _last_used_monotonic
    _last_used_monotonic = time.monotonic()
    if grammar is None and json_format:
        grammar = load_grammar(GENERIC_JSON_OBJECT_GRAMMAR)

    chat_messages = (
        messages
        if messages is not None
        else [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
    )

    if LLM_BACKEND == "apple_fm":
        try:
            return _call_llm_apple_fm(
                chat_messages=chat_messages,
                num_predict=num_predict,
                temperature=temperature,
                json_format=json_format,
                grammar=grammar,
            )
        except Exception as exc:
            LOGGER.error("llm: Apple Foundation Model generation failed: %s", exc)
            raise

    if LLM_BACKEND == "ollama":
        try:
            return _call_llm_ollama(
                chat_messages=chat_messages,
                num_predict=num_predict,
                temperature=temperature,
                json_format=json_format,
                grammar=grammar,
                images=images,
            )
        except Exception as exc:
            LOGGER.error("llm: Ollama generation failed: %s", exc)
            raise

    if LLM_BACKEND == "mlx" and not images:
        try:
            with _infer_lock:
                started = time.perf_counter()
                text = _call_llm_mlx(
                    chat_messages=chat_messages,
                    num_predict=num_predict,
                    temperature=temperature,
                    json_format=json_format,
                    grammar=grammar,
                )
                telemetry.record_llm(time.perf_counter() - started)
                release_mlx_cache()
            return text
        except Exception as exc:
            LOGGER.error("llm: MLX generation failed: %s", exc)
            raise

    if INFER_MODE == "sidecar" and not (images and MMPROJ_PATH):
        try:
            return _call_llm_sidecar(chat_messages, num_predict, temperature, grammar)
        except Exception as exc:
            LOGGER.error("llm: sidecar generation failed: %s", exc)
            raise

    llm = _get_mm_llm() if (images and MMPROJ_PATH) else _get_llm()

    call_kwargs: dict = dict(
        messages=chat_messages,
        max_tokens=num_predict,
        temperature=temperature,
    )
    if grammar is not None:
        call_kwargs["grammar"] = grammar

    try:
        with _infer_lock:
            _reset_llama_perf(llm)
            started = time.perf_counter()
            response = llm.create_chat_completion(**call_kwargs)
            telemetry.record_llm(
                time.perf_counter() - started,
                response.get("usage"),
                perf=_read_llama_perf(llm),
            )
        content = response["choices"][0]["message"]["content"].strip()
        if not content:
            LOGGER.warning(
                "LLM empty response: finish_reason=%s",
                response["choices"][0].get("finish_reason"),
            )
        return content
    except Exception as exc:
        LOGGER.error("llm: create_chat_completion failed: %s", exc)
        raise


def call_llm_audio(
    wav_path: str,
    prompt: str = "Transcribe this spoken command exactly. Output only the user's instruction, nothing else.",
    num_predict: int = 512,
    temperature: float = 0.0,
) -> str:
    if not MMPROJ_PATH:
        raise _multimodal_unavailable("call_llm_audio")

    if not os.path.isfile(wav_path):
        raise FileNotFoundError(f"Audio file not found: {wav_path}")

    ext = os.path.splitext(wav_path)[1].lower()
    fmt_map = {".wav": "wav", ".mp3": "mp3", ".flac": "flac"}
    audio_format = fmt_map.get(ext, "wav")

    with open(wav_path, "rb") as f:
        audio_b64 = base64.b64encode(f.read()).decode("ascii")

    LOGGER.info("llm: transcribing audio %s (%s, %d b64 chars)", wav_path, audio_format, len(audio_b64))

    llm = _get_mm_llm()
    with _infer_lock:
        response = llm.create_chat_completion(
            messages=[
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {
                                "data": audio_b64,
                                "format": audio_format,
                            },
                        },
                    ],
                },
            ],
            max_tokens=num_predict,
            temperature=temperature,
        )

    content = response["choices"][0]["message"]["content"].strip()
    LOGGER.info("llm: audio transcription result: %s", content[:120])
    return content


def call_llm_vision(
    img_path: str,
    prompt: str = "Describe all visible text on this screen.",
    system: str = "You are a screen reader. Extract and list all visible text from the image.",
    num_predict: int = 2048,
    temperature: float = 0.0,
) -> str:
    if not MMPROJ_PATH:
        raise _multimodal_unavailable("call_llm_vision")

    if not os.path.isfile(img_path):
        raise FileNotFoundError(f"Image file not found: {img_path}")

    ext = os.path.splitext(img_path)[1].lower()
    mime_map = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }
    mime = mime_map.get(ext, "image/png")

    with open(img_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("ascii")

    data_uri = f"data:{mime};base64,{img_b64}"

    LOGGER.info("llm: vision analysis of %s (%d b64 chars)", img_path, len(img_b64))

    llm = _get_mm_llm()
    with _infer_lock:
        response = llm.create_chat_completion(
            messages=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": data_uri},
                        },
                        {
                            "type": "text",
                            "text": prompt,
                        },
                    ],
                },
            ],
            max_tokens=num_predict,
            temperature=temperature,
        )

    content = response["choices"][0]["message"]["content"].strip()
    LOGGER.info("llm: vision result: %s", content[:120])
    return content


def extract_json(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    start = raw.find("{")
    if start == -1:
        return {}
    depth, end = 0, start
    for i in range(start, len(raw)):
        if raw[i] == "{":
            depth += 1
        elif raw[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    try:
        return json.loads(raw[start:end])
    except json.JSONDecodeError:
        return {}
