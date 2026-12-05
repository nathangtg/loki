"""Compatibility re-export of ``src.inference.llm``."""

from src.inference.llm import (  # noqa: F401
    LOGGER,
    _apply_chat_format,
    _build_base_llama_kwargs,
    _call_llm_mlx,
    _common_prefix_len,
    _get_llm,
    _get_mlx_llm,
    _get_mm_llm,
    _prepare_mlx_prompt_cache,
    _read_llama_perf,
    _reset_llama_perf,
    call_llm,
    call_llm_audio,
    call_llm_vision,
    extract_json,
    reset_kv_cache,
)
