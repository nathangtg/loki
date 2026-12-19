from __future__ import annotations

import http.client
import json
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.audio.tts import KokoroStreamingAdapter
from src.audio.tts import adapter as tts_adapter_mod
from src.audio.tts.artifacts import KokoroRuntime
from src.inference import embeddings, llm
from src.server import config, handler, readiness

TEST_TOKEN = "1234567890abcdef" * 4  # Synthetic credential, never used outside the test server.
AUTH = ("Authorization", f"Bearer {TEST_TOKEN}")


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch):
    monkeypatch.setattr(embeddings, "_embedding_model", None)
    monkeypatch.setattr(llm, "_llm_instance", None)
    monkeypatch.setattr(llm, "_mm_llm_instance", None)
    monkeypatch.setattr(llm, "_mlx_instance", None)
    monkeypatch.setattr(config, "_tts_adapter", None)
    monkeypatch.setattr(config, "_stt_engine", None)
    monkeypatch.setattr(llm, "release_mlx_cache", lambda: None)
    yield
    config.set_thermal_level("nominal")


def fake_kokoro() -> KokoroStreamingAdapter:
    runtime = KokoroRuntime(object(), Path("/local/af_heart.safetensors"), "a")
    adapter = KokoroStreamingAdapter(runtime_loader=lambda _: runtime)
    adapter.load()
    return adapter


def test_embedding_unload_is_idempotent_and_reloads_lazily(monkeypatch):
    embeddings._embedding_model = object()
    assert embeddings.unload_embedding_model() is True
    assert embeddings.unload_embedding_model() is False
    assert not embeddings.is_embedding_loaded()

    sentinel = object()
    monkeypatch.setattr(embeddings, "_gguf_model_path", lambda: "/local/embed.gguf")
    monkeypatch.setattr(embeddings, "_LlamaCppEmbeddingBackend", lambda _path: sentinel)
    assert embeddings.get_embedding_model() is sentinel
    assert embeddings.last_used_monotonic() is not None


def test_llm_unload_clears_every_backend_and_is_idempotent():
    llm._llm_instance, llm._mm_llm_instance, llm._mlx_instance = object(), object(), (object(), object())
    assert llm.unload_llm() is True
    assert not llm.is_llm_loaded()
    assert llm.unload_llm() is False


def test_llm_unload_refuses_to_interrupt_active_inference():
    llm._llm_instance = object()
    held, release = threading.Event(), threading.Event()

    def infer():
        with llm._infer_lock:
            held.set()
            release.wait(2)

    worker = threading.Thread(target=infer)
    worker.start()
    held.wait(2)
    try:
        with pytest.raises(llm.LLMBusyError):
            llm.unload_llm(wait_s=0.05)
        assert llm.is_llm_loaded()
    finally:
        release.set()
        worker.join(2)
    assert llm.unload_llm() is True


def test_kokoro_unload_drops_runtime_and_load_restores_it():
    adapter = fake_kokoro()
    assert adapter.is_loaded and adapter.last_used_monotonic is not None
    assert adapter.unload() is True
    assert not adapter.is_loaded
    assert adapter.unload() is False
    adapter.load()
    assert adapter.is_loaded


def test_evict_models_reports_each_target_and_skips_busy_ones(monkeypatch):
    embeddings._embedding_model = object()
    adapter = fake_kokoro()
    config._tts_adapter = adapter
    assert config.loaded_models() == {"llm": False, "embeddings": True, "tts": True, "stt": False}

    stream = adapter.synthesize("hello world.", "session-1")
    assert config.evict_models(["tts"]) == {"tts": "busy"}
    stream.close()

    assert config.evict_models() == {
        "embeddings": "evicted",
        "tts": "evicted",
        "llm": "not_loaded",
        "stt": "not_loaded",
    }
    assert config.evict_models() == dict.fromkeys(config.EVICT_TARGETS, "not_loaded")


def test_evict_idle_models_only_touches_models_past_the_ttl(monkeypatch):
    embeddings._embedding_model = object()
    llm._llm_instance = object()
    monkeypatch.setattr(embeddings, "_last_used_monotonic", 100.0)
    monkeypatch.setattr(llm, "_last_used_monotonic", 290.0)
    monkeypatch.setattr(config.time, "monotonic", lambda: 300.0)
    assert config.evict_idle_models(180) == {"embeddings": "evicted"}
    assert llm.is_llm_loaded()


def test_thermal_throttle_caps_segments_and_disables_stt_verification():
    engine = SimpleNamespace(verification_override=None)
    config._stt_engine = engine
    config.set_thermal_level("serious")
    assert engine.verification_override == "never" and tts_adapter_mod._segment_chars == 120
    config.set_thermal_level("critical")
    assert tts_adapter_mod._segment_chars == 80
    config.set_thermal_level("nominal")
    assert engine.verification_override is None
    assert tts_adapter_mod._segment_chars == tts_adapter_mod.MAX_SEGMENT_CHARS
    with pytest.raises(ValueError):
        config.set_thermal_level("melting")


def test_readiness_reports_loaded_models_footprint_and_thermal_level(monkeypatch):
    embeddings._embedding_model = object()
    monkeypatch.setattr(readiness, "phys_footprint", lambda: 512 * 2**20)
    _, payload = readiness.readiness()
    assert payload["loaded_models"]["embeddings"] is True
    assert payload["phys_footprint_mb"] == 512.0
    assert set(payload["idle_s"]) == set(config.EVICT_TARGETS)
    assert payload["idle_s"]["llm"] is None
    assert payload["thermal_level"] == "nominal"


@pytest.fixture
def api():
    with handler.LokiHTTPServer(0, TEST_TOKEN) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()

        def request(path, payload=None, *headers):
            body = json.dumps(payload).encode() if payload is not None else b""
            with closing(http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)) as conn:
                conn.request("POST", path, body=body, headers={"Content-Length": str(len(body)), **dict(headers)})
                response = conn.getresponse()
                return response.status, json.loads(response.read())

        try:
            yield request
        finally:
            server.shutdown()
            worker.join(timeout=2)


def test_runtime_endpoints_require_authentication(api):
    assert api("/runtime/evict", {"targets": ["llm"], "reason": "idle"})[0] == 401
    assert api("/runtime/throttle", {"thermal_level": "serious"})[0] == 401


def test_evict_endpoint_validates_and_evicts(api):
    embeddings._embedding_model = object()
    assert api("/runtime/evict", {"targets": ["gpu"], "reason": "idle"}, AUTH)[0] == 400
    assert api("/runtime/evict", {"targets": ["llm"], "reason": "because"}, AUTH)[0] == 400
    assert api("/runtime/evict", {"targets": [], "reason": "idle"}, AUTH)[0] == 400
    assert api("/runtime/evict", None, AUTH)[0] == 400
    assert api("/runtime/evict", {"targets": ["embeddings"], "reason": "memory_warning"}, AUTH) == (
        200,
        {"status": "ok", "results": {"embeddings": "evicted"}},
    )
    assert api("/runtime/evict", {"targets": ["embeddings"], "reason": "idle"}, AUTH)[1]["results"] == {
        "embeddings": "not_loaded",
    }


def test_evict_endpoint_returns_409_while_inference_is_active(api, monkeypatch):
    llm._llm_instance = object()
    monkeypatch.setattr(handler, "_EVICT_WAIT_SECONDS", {"idle": 0.0, "memory_warning": 0.0, "memory_critical": 0.05})
    held, release = threading.Event(), threading.Event()

    def infer():
        with llm._infer_lock:
            held.set()
            release.wait(3)

    worker = threading.Thread(target=infer)
    worker.start()
    held.wait(2)
    try:
        status, payload = api("/runtime/evict", {"targets": ["llm"], "reason": "memory_critical"}, AUTH)
    finally:
        release.set()
        worker.join(2)
    assert (status, payload) == (409, {"status": "busy", "results": {"llm": "busy"}})
    assert llm.is_llm_loaded()


def test_throttle_endpoint_sets_and_validates_level(api):
    assert api("/runtime/throttle", {"thermal_level": "serious"}, AUTH) == (
        200,
        {"status": "ok", "thermal_level": "serious"},
    )
    assert config.get_thermal_level() == "serious"
    assert api("/runtime/throttle", {"thermal_level": "lava"}, AUTH)[0] == 400
