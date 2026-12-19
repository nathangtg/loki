from __future__ import annotations

import logging
import os
import sys
import threading
import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Optional

from src.runtime_policy import OfflinePolicyError, strict_offline

# The speech engines are imported inside their getters, so a missing or broken engine fails at first use
# (warmup logs it and the server keeps running) instead of when this module is imported.
if TYPE_CHECKING:
    from src.audio.stt import SpeculativeStreamingEngine
    from src.audio.tts import KokoroStreamingAdapter, MacOSSystemSpeechAdapter

TTS_BACKEND = os.getenv("LOKI_TTS_BACKEND", "system").strip().lower()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
LOGGER = logging.getLogger("loki.server")


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        LOGGER.warning("%s=%r is not an integer, using default %d", name, raw, default)
        return default
    if value <= 0:
        LOGGER.warning("%s=%r must be positive, using default %d", name, raw, default)
        return default
    return value


JOB_TTL_SECONDS = _env_int("LOKI_JOB_TTL_SECONDS", 3600)
MAX_RETAINED_JOBS = _env_int("LOKI_MAX_RETAINED_JOBS", 200)
MAX_STEPS_PER_JOB = _env_int("LOKI_MAX_STEPS_PER_JOB", 200)
MAX_MESSAGES_PER_JOB = _env_int("LOKI_MAX_MESSAGES_PER_JOB", 200)
JOB_SWEEP_INTERVAL_SECONDS = _env_int("LOKI_JOB_SWEEP_INTERVAL_SECONDS", 60)

pipeline_lock = threading.Lock()

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
job_progress = threading.Condition(jobs_lock)
job_events: dict[str, threading.Event] = {}
job_done_events: dict[str, threading.Event] = {}
job_cancel_events: dict[str, threading.Event] = {}

_stt_engine: Optional[SpeculativeStreamingEngine] = None
_stt_lock = threading.Lock()
_tts_adapter: Optional[KokoroStreamingAdapter] = None
_tts_lock = threading.Lock()
_system_tts_adapter: Optional[MacOSSystemSpeechAdapter] = None
_system_tts_lock = threading.Lock()


EVICT_TARGETS = ("embeddings", "tts", "llm", "stt")
THERMAL_LEVELS = ("nominal", "fair", "serious", "critical")
_KOKORO_SEGMENT_CHARS = {"serious": 120, "critical": 80}
_stt_last_used: Optional[float] = None
_thermal_level = "nominal"


def get_thermal_level() -> str:
    return _thermal_level


def set_thermal_level(level: str) -> str:
    """Applies runtime hints for a thermal level: shorter Kokoro segments and no speculative STT verification."""
    global _thermal_level
    if level not in THERMAL_LEVELS:
        raise ValueError(f"Unknown thermal level: {level!r}")
    _thermal_level = level
    _apply_throttle()
    return level


def _apply_throttle() -> None:
    hot = _thermal_level in ("serious", "critical")
    if _stt_engine is not None:
        _stt_engine.verification_override = "never" if hot else None
    tts_adapter = sys.modules.get("src.audio.tts.adapter")
    if tts_adapter is not None:
        tts_adapter.set_segment_chars(_KOKORO_SEGMENT_CHARS.get(_thermal_level))


def get_stt_engine() -> SpeculativeStreamingEngine:
    global _stt_engine, _stt_last_used
    if _stt_engine is None:
        with _stt_lock:
            if _stt_engine is None:
                from src.audio.stt import SpeculativeStreamingEngine

                _stt_engine = SpeculativeStreamingEngine()
                _apply_throttle()
    _stt_last_used = time.monotonic()
    return _stt_engine


def get_tts_adapter() -> KokoroStreamingAdapter:
    global _tts_adapter
    if _tts_adapter is None:
        with _tts_lock:
            if _tts_adapter is None:
                from src.audio.tts import KokoroStreamingAdapter

                _tts_adapter = KokoroStreamingAdapter()
                _apply_throttle()
    return _tts_adapter


def _loaded_module(name: str):
    return sys.modules.get(name)


def loaded_models() -> dict[str, bool]:
    llm = _loaded_module("src.inference.llm")
    embeddings = _loaded_module("src.inference.embeddings")
    return {
        "llm": bool(llm and llm.is_llm_loaded()),
        "embeddings": bool(embeddings and embeddings.is_embedding_loaded()),
        "tts": bool(_tts_adapter and _tts_adapter.is_loaded),
        "stt": bool(_stt_engine and _stt_engine.is_loaded),
    }


def _last_used(target: str) -> Optional[float]:
    if target == "llm":
        mod = _loaded_module("src.inference.llm")
        return mod.last_used_monotonic() if mod else None
    if target == "embeddings":
        mod = _loaded_module("src.inference.embeddings")
        return mod.last_used_monotonic() if mod else None
    if target == "tts":
        return _tts_adapter.last_used_monotonic if _tts_adapter else None
    return _stt_last_used


def model_idle_s() -> dict[str, Optional[float]]:
    """Seconds since each loaded model was last used; None when unloaded or never used."""
    now = time.monotonic()
    loaded = loaded_models()
    return {
        t: (None if not loaded[t] or (last := _last_used(t)) is None else round(max(0.0, now - last), 1))
        for t in EVICT_TARGETS
    }


def _evict_one(target: str, wait_s: float) -> str:
    if target == "llm":
        mod = _loaded_module("src.inference.llm")
        if mod is None:
            return "not_loaded"
        try:
            return "evicted" if mod.unload_llm(wait_s) else "not_loaded"
        except mod.LLMBusyError:
            return "busy"
    if target == "embeddings":
        mod = _loaded_module("src.inference.embeddings")
        return "evicted" if mod and mod.unload_embedding_model() else "not_loaded"
    if target == "tts":
        if _tts_adapter is None or not _tts_adapter.is_loaded:
            return "not_loaded"
        if _tts_adapter.is_busy:
            return "busy"
        return "evicted" if _tts_adapter.unload() else "not_loaded"
    if _stt_engine is None or not _stt_engine.is_loaded:
        return "not_loaded"
    if _stt_engine.has_active_sessions:
        return "busy"
    _stt_engine.unload()
    return "evicted"


def evict_models(targets: Iterable[str] = EVICT_TARGETS, *, wait_s: float = 0.0) -> dict[str, str]:
    """Unloads each target; returns target -> evicted | not_loaded | busy. Idempotent, and reloads happen lazily."""
    return {target: _evict_one(target, wait_s) for target in targets}


def evict_idle_models(max_idle_s: float, targets: Iterable[str] = EVICT_TARGETS) -> dict[str, str]:
    now = time.monotonic()
    loaded = loaded_models()
    idle = [t for t in targets if loaded.get(t) and (last := _last_used(t)) is not None and now - last >= max_idle_s]
    return evict_models(idle)


def get_system_tts_adapter() -> MacOSSystemSpeechAdapter:
    global _system_tts_adapter
    if _system_tts_adapter is None:
        with _system_tts_lock:
            if _system_tts_adapter is None:
                from src.audio.tts import (
                    MacOSSystemSpeechAdapter,
                    TTSValidationError,
                    detect_preferred_macos_voice,
                )

                voice = os.getenv("LOKI_SYSTEM_TTS_VOICE") or detect_preferred_macos_voice()
                try:
                    rate = int(os.getenv("LOKI_SYSTEM_TTS_RATE", "185"))
                except ValueError:
                    raise TTSValidationError("LOKI_SYSTEM_TTS_RATE must be an integer") from None
                _system_tts_adapter = MacOSSystemSpeechAdapter(voice=voice, rate=rate)
    return _system_tts_adapter


def get_active_tts_adapter() -> KokoroStreamingAdapter | MacOSSystemSpeechAdapter:
    backend = os.getenv("LOKI_TTS_BACKEND", TTS_BACKEND).strip().lower()
    if backend == "kokoro":
        try:
            adapter = get_tts_adapter()
            if not adapter.is_loaded:
                adapter.load()
            return adapter
        except Exception as exc:
            if strict_offline():
                raise OfflinePolicyError(
                    "Local Kokoro is unavailable. Verify its artifacts or select system speech."
                ) from None
            LOGGER.warning("voice: Kokoro TTS load failed (%s), falling back to macOS system speech", exc)
    sys_adapter = get_system_tts_adapter()
    if not sys_adapter.is_loaded:
        sys_adapter.load()
    return sys_adapter
