from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os

from src.server.config import LOGGER, TTS_BACKEND
from src.server.config import get_stt_engine, get_system_tts_adapter, get_tts_adapter
from src.graph.llm import call_llm
from src.knowledge.vector_store import get_embedding_model, VectorStore
from src.knowledge.site_knowledge import SiteKnowledge
from src.knowledge.app_knowledge import AppKnowledge


def warmup() -> None:
    tasks = [_warmup_stt, _warmup_system_tts, _warmup_llm, _warmup_apps]
    if os.getenv("LOKI_TTS_BACKEND", TTS_BACKEND).strip().lower() == "kokoro":
        tasks.append(_warmup_tts)
    else:
        LOGGER.info("Warmup: skipping Kokoro MLX TTS (using macOS system speech by default to save Unified Memory)")
    LOGGER.info("Warmup: deferring EmbeddingGemma load until first semantic lookup (saves startup time & RAM)")

    with ThreadPoolExecutor(max_workers=len(tasks), thread_name_prefix="loki-warmup") as pool:
        futures = [pool.submit(fn) for fn in tasks]
        for fut in futures:
            fut.result()


def _warmup_stt() -> None:
    LOGGER.info("Warmup: pre-loading STT speculative engine")
    try:
        engine = get_stt_engine()
        engine.load()
        LOGGER.info("Warmup: STT speculative engine loaded and resident in Unified Memory.")
    except Exception as exc:
        LOGGER.warning("Warmup: STT engine init failed — %s", exc)


def _warmup_system_tts() -> None:
    LOGGER.info("Warmup: initialising macOS system speech fallback")
    try:
        adapter = get_system_tts_adapter()
        adapter.load()
        LOGGER.info("Warmup: macOS system speech fallback ready.")
    except Exception as exc:
        LOGGER.warning("Warmup: system speech init failed — %s", exc)


def _warmup_tts() -> None:
    LOGGER.info("Warmup: pre-loading Kokoro TTS adapter")
    try:
        adapter = get_tts_adapter()
        adapter.load()
        LOGGER.info("Warmup: Kokoro TTS model loaded and resident in Unified Memory.")
    except Exception as exc:
        LOGGER.warning("Warmup: TTS adapter init failed — %s", exc)


def _warmup_llm() -> None:
    LOGGER.info("Warmup: initialising LLM")
    try:
        call_llm("You are a test.", "hi", num_predict=1, temperature=0.0)
        LOGGER.info("Warmup: LLM loaded and resident in-process.")
    except Exception as exc:
        LOGGER.warning("Warmup: LLM init failed — %s", exc)


def _warmup_vectors() -> None:
    LOGGER.info("Warmup: loading EmbeddingGemma-300M …")
    try:
        get_embedding_model()
        LOGGER.info("Warmup: embedding model loaded")

        sk = SiteKnowledge()
        count = sk.sync_vectors()
        vs = VectorStore()
        LOGGER.info("Warmup: Qdrant ready — %d entries (%d new)", vs.count, count)
    except Exception as exc:
        LOGGER.warning("Warmup: VectorStore sync failed — %s", exc)


def _warmup_apps() -> None:
    try:
        ak = AppKnowledge()
        apps = ak.get_installed_apps()
        LOGGER.info("Warmup: AppKnowledge initialized with %d applications", len(apps))
    except Exception as exc:
        LOGGER.warning("Warmup: AppKnowledge init failed — %s", exc)
