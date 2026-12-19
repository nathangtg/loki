"""Measures the phys_footprint drop (macOS) after evicting EmbeddingGemma and Kokoro.

Usage: uv run python scripts/benchmarks/measure_eviction.py
Requires the embedding GGUF (`make embeddings-gguf`) and Kokoro artifacts; missing models are skipped.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.runtime_memory import phys_footprint  # noqa: E402
from src.server import config  # noqa: E402


def mb() -> float:
    value = phys_footprint()
    if value is None:
        sys.exit("phys_footprint is only available on macOS")
    return value / 2**20


def measure(name: str, load, target: str) -> None:
    before = mb()
    try:
        load()
    except Exception as exc:
        print(f"{name}: skipped ({type(exc).__name__}: {exc})")
        return
    loaded = mb()
    result = config.evict_models([target])[target]
    after = mb()
    print(
        f"{name}: baseline {before:.0f} MB -> loaded {loaded:.0f} MB -> {result} {after:.0f} MB "
        f"(freed {loaded - after:.0f} MB of {loaded - before:.0f} MB)"
    )


def load_embeddings() -> None:
    from src.inference.embeddings import embed_query

    embed_query("measure eviction", use_cache=False)


def load_kokoro() -> None:
    config.get_tts_adapter().load()


if __name__ == "__main__":
    measure("embeddings", load_embeddings, "embeddings")
    measure("kokoro", load_kokoro, "tts")
