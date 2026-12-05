"""Standalone local inference engine: LLM backends, GBNF grammars, embeddings, and telemetry."""

from src.inference import config, embeddings, grammar, llm, telemetry
from src.inference.embeddings import (
    embed_document,
    embed_documents,
    embed_query,
    get_embedding_model,
)
from src.inference.grammar import (
    GENERIC_JSON_OBJECT_GRAMMAR,
    deterministic_json_prefix,
    grammar_cache_stats,
    load_grammar,
)
from src.inference.llm import (
    call_llm,
    call_llm_audio,
    call_llm_vision,
    extract_json,
    reset_kv_cache,
)

__all__ = [
    "config",
    "embeddings",
    "grammar",
    "llm",
    "telemetry",
    "call_llm",
    "call_llm_audio",
    "call_llm_vision",
    "extract_json",
    "reset_kv_cache",
    "GENERIC_JSON_OBJECT_GRAMMAR",
    "deterministic_json_prefix",
    "grammar_cache_stats",
    "load_grammar",
    "embed_document",
    "embed_documents",
    "embed_query",
    "get_embedding_model",
]
