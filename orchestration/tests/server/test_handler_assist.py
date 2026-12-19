from __future__ import annotations

import io
import json
import os
from types import SimpleNamespace

import pytest

import src.server.handler as handler_mod


class _Thread:
    started: list[dict] = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.spec = {"target": target, "args": args, "kwargs": kwargs or {}, "daemon": daemon, "name": name}

    def start(self):
        type(self).started.append(self.spec)


class _Session:
    session_id = "sess-1"

    def __init__(self, text: str, fail_on_add: bool = False):
        self.text = text
        self.fail_on_add = fail_on_add
        self.chunks = 0

    def add_audio(self, chunk):
        if self.fail_on_add:
            raise RuntimeError("stt failed")
        self.chunks += 1

    def finalize(self):
        return SimpleNamespace(text=self.text)

    def get_metrics(self):
        return SimpleNamespace(
            compute_savings_pct=61.234, verification_triggered=True, mean_entropy=0.41234, total_chunks=7
        )


class _Engine:
    is_loaded = True

    def __init__(self, session: _Session):
        self.session = session
        self.released: list[str] = []

    def create_session(self, session_id):
        return self.session

    def release_session(self, session_id):
        self.released.append(session_id)


def _handler(body: bytes, content_type: str = "audio/wav", extra: dict | None = None):
    h = object.__new__(handler_mod.LokiHandler)
    h.headers = {"Content-Type": content_type, "Content-Length": str(len(body)), **(extra or {})}
    h.rfile = io.BytesIO(body)
    h.responses = []
    h._respond = lambda code, payload: h.responses.append((code, payload))
    return h


@pytest.fixture
def env(monkeypatch):
    _Thread.started = []
    handler_mod.jobs.clear()
    handler_mod.job_done_events.clear()
    stopped: list[bool] = []
    paths: list[str] = []
    engine = _Engine(_Session("open notes"))
    monkeypatch.setattr(handler_mod.threading, "Thread", _Thread)
    monkeypatch.setattr(handler_mod, "stop_system_speech", lambda: stopped.append(True))
    monkeypatch.setattr(handler_mod, "get_stt_engine", lambda: engine)
    monkeypatch.setattr(handler_mod, "read_wav_as_16k_mono_f32", lambda path: paths.append(path) or [0.0] * 3200)
    monkeypatch.setattr(handler_mod, "VOICE_SAMPLE_RATE_HZ", 16000)
    yield SimpleNamespace(engine=engine, stopped=stopped, paths=paths)
    handler_mod.jobs.clear()
    handler_mod.job_done_events.clear()


def test_text_assist_creates_a_job_and_starts_the_pipeline(env):
    body = json.dumps({"command": "  open notes  "}).encode()
    h = _handler(body, "application/json", {"X-Loki-Client-TTS": "1"})
    h._handle_assist()
    (code, payload), = h.responses
    assert code == 202 and payload["status"] == "accepted"
    job = handler_mod.jobs[payload["job_id"]]
    assert job["status"] == "running"
    assert job["result"] is None
    assert job["steps"] == []
    assert job["messages"] == []
    assert job["question"] is None
    assert isinstance(job.get("started_at"), float)
    (spec,) = _Thread.started
    assert spec["target"] is handler_mod.run_pipeline_async
    assert spec["args"] == (payload["job_id"], "open notes")
    assert spec["kwargs"] == {"client_handles_tts": True}
    assert spec["daemon"] is True and spec["name"] == f"loki-pipeline-{payload['job_id'][:8]}"
    assert env.stopped == [True] and payload["job_id"] in handler_mod.job_done_events


@pytest.mark.parametrize("body,message", [(b"not json", "Invalid JSON"), (json.dumps({"command": "  "}).encode(), "Empty command")])
def test_text_assist_rejects_bad_input(env, body, message):
    h = _handler(body, "application/json")
    h._handle_assist()
    assert h.responses == [(400, {"status": "error", "message": message})]
    assert _Thread.started == []


def test_audio_assist_transcribes_and_starts_a_job(env):
    h = _handler(b"RIFFdata", extra={"X-Loki-Client-TTS": "yes"})
    h._handle_assist_audio()
    (code, payload), = h.responses
    assert code == 202
    assert payload["transcription"] == "open notes"
    assert payload["stt_metrics"] == {
        "compute_savings_pct": 61.2, "verification_triggered": True, "mean_entropy": 0.412, "total_chunks": 7,
    }
    job = handler_mod.jobs[payload["job_id"]]
    assert job["messages"] == [{"type": "transcription", "content": "open notes"}] and job["status"] == "running"
    (spec,) = _Thread.started
    assert spec["args"] == (payload["job_id"], "open notes")
    assert spec["kwargs"] == {"speak_response": True, "client_handles_tts": True}
    assert env.engine.session.chunks == 2 and env.engine.released == ["sess-1"]
    assert env.stopped == [True]
    assert not os.path.exists(env.paths[0]) and env.paths[0].endswith(".wav")


@pytest.mark.parametrize("content_type,suffix", [("audio/mp3", ".mp3"), ("audio/flac", ".flac"), ("audio/wav", ".wav")])
def test_audio_suffix_follows_the_content_type(env, content_type, suffix):
    h = _handler(b"data", content_type)
    h._handle_assist_audio()
    assert env.paths[0].endswith(suffix)


@pytest.mark.parametrize("value,expected", [("1", True), ("true", True), ("yes", True), (" 1 ", True), ("0", False), ("", False)])
def test_client_tts_header_values(env, value, expected):
    h = _handler(b"data", extra={"X-Loki-Client-TTS": value})
    h._handle_assist_audio()
    assert _Thread.started[0]["kwargs"]["client_handles_tts"] is expected


def test_audio_assist_falls_back_to_the_llm_when_stt_fails(env, monkeypatch):
    env.engine.session.fail_on_add = True
    heard: list[str] = []
    monkeypatch.setattr(handler_mod, "call_llm_audio", lambda path: heard.append(path) or "  from the llm  ")
    h = _handler(b"data")
    h._handle_assist_audio()
    (code, payload), = h.responses
    assert code == 202 and payload["transcription"] == "from the llm" and "stt_metrics" not in payload
    assert heard == env.paths and not os.path.exists(heard[0])


def test_audio_assist_rejects_empty_audio_and_empty_transcription(env, monkeypatch):
    h = _handler(b"", extra={"Content-Length": "0"})
    h._handle_assist_audio()
    assert h.responses == [(400, {"status": "error", "message": "Empty request body"})]

    h = _handler(b"data")
    monkeypatch.setattr(handler_mod.LokiHandler, "_extract_multipart_audio", lambda self, n: None)
    h.headers["Content-Type"] = "multipart/form-data; boundary=x"
    h._handle_assist_audio()
    assert h.responses == [(400, {"status": "error", "message": "No audio data received"})]

    env.engine.session.text = "   "
    h = _handler(b"data")
    h._handle_assist_audio()
    assert h.responses == [(400, {"status": "error", "message": "Could not transcribe audio"})]
    assert not os.path.exists(env.paths[-1]) and _Thread.started == []


def test_unexpected_errors_become_a_500(env, monkeypatch):
    env.engine.session.fail_on_add = True

    def boom(path):
        raise RuntimeError("model missing")

    monkeypatch.setattr(handler_mod, "call_llm_audio", boom)
    h = _handler(b"data")
    h._handle_assist_audio()
    assert h.responses == [(500, {"status": "error", "message": "model missing"})]
    assert not os.path.exists(env.paths[0])
