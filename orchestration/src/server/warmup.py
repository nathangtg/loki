from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor

from src.graph.llm import call_llm
from src.inference.config import INFER_MODE
from src.knowledge.app_knowledge import AppKnowledge
from src.knowledge.site_knowledge import SiteKnowledge
from src.knowledge.vector_store import VectorStore, get_embedding_model
from src.paths import STATE_DIR
from src.runtime_policy import OfflinePolicyError, strict_offline
from src.server.config import LOGGER, TTS_BACKEND, get_stt_engine, get_system_tts_adapter, get_tts_adapter
from src.server.readiness import set_component, set_starting

_voice_lock = threading.Lock()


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
    if not _voice_lock.acquire(blocking=False):
        return
    try:
        _load_stt()
    finally:
        _voice_lock.release()


def _load_stt() -> None:
    LOGGER.info("Warmup: pre-loading STT speculative engine")
    try:
        engine = get_stt_engine()
        if strict_offline():
            from src.audio.stt.artifacts import MoonshineVariant, verify_artifacts, verify_crc32c

            variant = MoonshineVariant.SMALL_STREAMING
            if verify_artifacts(variant) or verify_crc32c(variant):
                raise OfflinePolicyError("Prepare and verify both Moonshine artifacts before going offline.")
        engine.load()
        set_component("voice_input", ready=True)
        LOGGER.info("Warmup: STT speculative engine loaded and resident in Unified Memory.")
    except Exception as exc:
        detail = (
            "Set up voice in Loki to download and verify Moonshine."
            if STATE_DIR is not None
            else "Prepare and verify Moonshine with make stt and make verify."
        )
        set_component("voice_input", ready=False, detail=detail)
        LOGGER.warning("Warmup: STT engine init failed — %s", exc)


def start_voice_setup() -> bool:
    if not _voice_lock.acquire(blocking=False):
        return False

    def prepare() -> None:
        try:
            from src.audio.stt.provision import prepare_voice_models

            if prepare_voice_models():
                raise RuntimeError("Voice model verification failed.")
            _load_stt()
        except Exception:
            LOGGER.warning("Voice model setup failed.")
            set_component("voice_input", ready=False, detail="Could not set up voice. Check your connection and retry.")
        finally:
            _voice_lock.release()

    set_starting("voice_input", "Downloading and verifying voice models…")
    threading.Thread(target=prepare, daemon=True, name="loki-voice-setup").start()
    return True


def _warmup_system_tts() -> None:
    LOGGER.info("Warmup: initialising macOS system speech fallback")
    try:
        adapter = get_system_tts_adapter()
        adapter.load()
        if os.getenv("LOKI_TTS_BACKEND", TTS_BACKEND).strip().lower() != "kokoro":
            set_component("voice_output", ready=True)
        LOGGER.info("Warmup: macOS system speech fallback ready.")
    except Exception as exc:
        if os.getenv("LOKI_TTS_BACKEND", TTS_BACKEND).strip().lower() != "kokoro":
            set_component("voice_output", ready=False, detail="Install a macOS speech voice before going offline.")
        LOGGER.warning("Warmup: system speech init failed — %s", exc)


def _warmup_tts() -> None:
    LOGGER.info("Warmup: pre-loading Kokoro TTS adapter")
    try:
        adapter = get_tts_adapter()
        adapter.load()
        set_component("voice_output", ready=True)
        LOGGER.info("Warmup: Kokoro TTS model loaded and resident in Unified Memory.")
    except Exception as exc:
        set_component("voice_output", ready=False, detail="Prepare Kokoro with make tts or choose macOS system speech.")
        LOGGER.warning("Warmup: TTS adapter init failed — %s", exc)


def _warmup_llm() -> None:
    LOGGER.info("Warmup: initialising LLM")
    try:
        call_llm("You are a test.", "hi", num_predict=1, temperature=0.0)
        set_component("text", ready=True)
        if INFER_MODE == "sidecar":
            LOGGER.info("Warmup: LLM worker ready in the loki-runtime sidecar.")
        else:
            LOGGER.info("Warmup: LLM loaded and resident in-process.")
    except OfflinePolicyError as exc:
        set_component("text", ready=False, detail=str(exc))
        LOGGER.warning("Warmup: %s", exc)
    except Exception as exc:
        set_component("text", ready=False, detail="Check the installed LLM and backend settings.")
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
        set_component("app_inventory", ready=True)
        LOGGER.info("Warmup: AppKnowledge initialized with %d applications", len(apps))
    except Exception as exc:
        set_component("app_inventory", ready=False, detail="Could not read the local application inventory.")
        LOGGER.warning("Warmup: AppKnowledge init failed — %s", exc)
