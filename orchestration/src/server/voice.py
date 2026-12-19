from __future__ import annotations

import threading
from typing import Optional

from src.runtime_policy import OfflinePolicyError, strict_offline
from src.server.config import LOGGER, get_active_tts_adapter, get_stt_engine, pipeline_lock
from src.server.pipeline import run_pipeline
from src.voice import VoiceSessionHandles, VoiceSessionManager

_voice_manager: Optional[VoiceSessionManager] = None
_voice_manager_lock = threading.Lock()


def get_voice_manager() -> VoiceSessionManager:
    global _voice_manager
    if _voice_manager is None:
        with _voice_manager_lock:
            if _voice_manager is None:
                def _handles_factory(*, client_handles_tts: bool) -> VoiceSessionHandles:
                    stt_engine = get_stt_engine()
                    if not stt_engine.is_loaded:
                        try:
                            stt_engine.load()
                        except Exception as exc:
                            if strict_offline():
                                raise OfflinePolicyError("Local speech recognition is unavailable. Verify Moonshine or submit text.") from None
                            LOGGER.warning("voice: STT engine load failed — %s", exc)
                    tts_adapter = None if client_handles_tts else get_active_tts_adapter()
                    return VoiceSessionHandles(
                        stt_engine=stt_engine,
                        tts_adapter=tts_adapter,
                        pipeline_lock=pipeline_lock,
                        run_pipeline=run_pipeline,
                    )

                _voice_manager = VoiceSessionManager(handles_factory=_handles_factory)
                _voice_manager.start_sweeper()
    return _voice_manager


def cancel_voice_sessions() -> None:
    manager = _voice_manager
    if manager is not None:
        manager.cancel_active_sessions()
