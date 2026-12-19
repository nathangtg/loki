from __future__ import annotations

import importlib
import io
import json
import os
import sys
import threading
import time

import numpy as np
import pytest

import src.server.handler as handler_mod
from src import runtime_memory, runtime_policy
from src.inference import config as inference_config
from src.inference import embedding_artifacts, embeddings, llm
from src.server import readiness


@pytest.mark.parametrize(
    "env,ram,expected",
    [
        ("8gb", 64 * 1024**3, "8gb"),
        ("standard", 8 * 1024**3, "standard"),
        ("auto", 8 * 1024**3, "8gb"),
        ("auto", 16 * 1024**3, "standard"),
        ("auto", 0, "standard"),
        ("bogus", 8 * 1024**3, "8gb"),
    ],
)
def test_memory_profile_resolution(monkeypatch, env, ram, expected):
    monkeypatch.setenv("LOKI_MEMORY_PROFILE", env)
    monkeypatch.setattr(runtime_memory, "physical_memory_bytes", lambda: ram)
    assert runtime_memory.memory_profile() == expected


@pytest.mark.skipif(sys.platform != "darwin", reason="proc_pid_rusage is macOS-only")
def test_phys_footprint_reads_this_process():
    current = runtime_memory.phys_footprint()
    peak = runtime_memory.lifetime_max_phys_footprint(os.getpid())
    assert current and current > 0
    assert peak >= current


def test_phys_footprint_is_none_for_a_missing_process():
    assert runtime_memory.phys_footprint(2**31 - 2) is None


def _reload_config(monkeypatch, **env):
    with monkeypatch.context() as m:
        for key in ("LOKI_MLOCK", "LOKI_PROMPT_CACHE_MB", "LOKI_N_BATCH", "LOKI_MMPROJ_PATH", "LOKI_PROMPT_COMPRESSION"):
            m.delenv(key, raising=False)
        for key, value in env.items():
            m.setenv(key, value)
        snapshot = {
            name: getattr(importlib.reload(inference_config), name)
            for name in ("MEMORY_PROFILE", "USE_MLOCK", "PROMPT_CACHE_MB", "N_BATCH", "MMPROJ_PATH",
                         "PROMPT_COMPRESSION_ENABLED")
        }
        snapshot["issues"] = inference_config.over_budget_settings()
    importlib.reload(inference_config)
    return snapshot


def test_8gb_profile_defaults(monkeypatch):
    cfg = _reload_config(monkeypatch, LOKI_MEMORY_PROFILE="8gb", LOKI_MMPROJ_PATH="/models/mmproj.gguf",
                         LOKI_PROMPT_COMPRESSION="1")
    assert cfg["MEMORY_PROFILE"] == "8gb"
    assert cfg["USE_MLOCK"] is False
    assert cfg["PROMPT_CACHE_MB"] == 0
    assert cfg["N_BATCH"] == 256
    assert cfg["MMPROJ_PATH"] == ""
    assert cfg["PROMPT_COMPRESSION_ENABLED"] is False
    assert any("LOKI_MMPROJ_PATH" in issue for issue in cfg["issues"])
    assert any("LOKI_PROMPT_COMPRESSION" in issue for issue in cfg["issues"])


def test_8gb_profile_warns_on_explicit_over_budget_values(monkeypatch):
    cfg = _reload_config(monkeypatch, LOKI_MEMORY_PROFILE="8gb", LOKI_MLOCK="1", LOKI_PROMPT_CACHE_MB="512")
    assert cfg["USE_MLOCK"] is True and cfg["PROMPT_CACHE_MB"] == 512
    assert any("LOKI_MLOCK" in issue for issue in cfg["issues"])
    assert any("LOKI_PROMPT_CACHE_MB" in issue for issue in cfg["issues"])


def test_standard_profile_keeps_mlock_and_drops_the_ram_cache(monkeypatch):
    cfg = _reload_config(monkeypatch, LOKI_MEMORY_PROFILE="standard", LOKI_MMPROJ_PATH="/models/mmproj.gguf")
    assert cfg["USE_MLOCK"] is True
    assert cfg["PROMPT_CACHE_MB"] == 0
    assert cfg["N_BATCH"] == 512
    assert cfg["MMPROJ_PATH"] == "/models/mmproj.gguf"
    assert cfg["issues"] == []


class _FakeEmbedLlama:
    def __init__(self):
        self.calls: list[list[str]] = []

    def embed(self, texts, normalize=False, truncate=True):
        self.calls.append(list(texts))
        return [[float(len(t)), 1.0, 0.0] for t in texts]


def test_gguf_backend_applies_embeddinggemma_prompts():
    backend = object.__new__(embeddings._LlamaCppEmbeddingBackend)
    backend._llm = _FakeEmbedLlama()

    query = backend.encode_query("open tab")
    docs = backend.encode_document(["New Tab", "Close", "Back"], batch_size=2)

    assert backend._llm.calls[0] == ["task: search result | query: open tab"]
    assert backend._llm.calls[1:] == [
        ["title: none | text: New Tab", "title: none | text: Close"],
        ["title: none | text: Back"],
    ]
    assert query.shape == (3,) and docs.shape == (3, 3) and docs.dtype == np.float32


@pytest.fixture
def fresh_embeddings(monkeypatch):
    monkeypatch.setattr(embeddings, "_embedding_model", None)
    monkeypatch.setattr(embeddings, "strict_offline", lambda: False)
    monkeypatch.setattr(embeddings, "_EMBED_ONNX_PATH", "")
    return monkeypatch


def test_gguf_backend_is_preferred_when_provisioned(fresh_embeddings):
    built: list[str] = []
    fresh_embeddings.setattr(embeddings, "_gguf_model_path", lambda: "/weights/embed.gguf")
    fresh_embeddings.setattr(embeddings, "_LlamaCppEmbeddingBackend", lambda path: built.append(path) or "gguf")
    assert embeddings.get_embedding_model() == "gguf"
    assert built == ["/weights/embed.gguf"]


def test_8gb_profile_refuses_the_torch_backend(fresh_embeddings):
    fresh_embeddings.setattr(embeddings, "_gguf_model_path", lambda: "")
    fresh_embeddings.setattr(embeddings, "is_constrained", lambda: True)
    fresh_embeddings.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(RuntimeError, match="make embeddings-gguf"):
        embeddings.get_embedding_model()


def test_default_gguf_path_is_used_only_when_present(fresh_embeddings, tmp_path):
    fresh_embeddings.setattr(embeddings, "_EMBED_GGUF_PATH", "")
    fresh_embeddings.delenv("LOKI_EMBED_GGUF_PATH", raising=False)
    fresh_embeddings.setattr(embedding_artifacts, "DEFAULT_MODEL_DIR", tmp_path)
    assert embeddings._gguf_model_path() == ""
    target = tmp_path / embedding_artifacts.load_artifact_contract().filename
    target.write_bytes(b"gguf")
    assert embeddings._gguf_model_path() == str(target)


def test_embedding_manifest_and_verification(tmp_path):
    contract = embedding_artifacts.load_artifact_contract()
    assert contract.filename.endswith(".gguf") and len(contract.sha256) == 64
    wrong = tmp_path / contract.filename
    wrong.write_bytes(b"not the model")
    assert "Size mismatch" in embedding_artifacts.verify_artifact(wrong, contract)[0]
    assert "Missing file" in embedding_artifacts.verify_artifact(tmp_path / "absent.gguf", contract)[0]


def test_multimodal_calls_explain_the_8gb_profile(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "MMPROJ_PATH", "")
    monkeypatch.setattr(llm, "is_constrained", lambda: True)
    with pytest.raises(RuntimeError, match="8 GB memory profile"):
        llm.call_llm_vision(str(tmp_path / "shot.png"))
    with pytest.raises(RuntimeError, match="8 GB memory profile"):
        llm.call_llm_audio(str(tmp_path / "cmd.wav"))


def test_llm_calls_never_decode_concurrently(monkeypatch):
    active = {"now": 0, "max": 0}
    guard = threading.Lock()

    class FakeLlama:
        def create_chat_completion(self, **kwargs):
            with guard:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.05)
            with guard:
                active["now"] -= 1
            return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}], "usage": {}}

    monkeypatch.setattr(llm, "LLM_BACKEND", "llamacpp")
    monkeypatch.setattr(llm, "_get_llm", lambda: FakeLlama())
    threads = [threading.Thread(target=llm.call_llm, args=("sys", f"user {i}")) for i in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert active["max"] == 1


def test_8gb_profile_does_not_fall_back_to_llm_audio(monkeypatch):
    def unavailable(*_args):
        raise RuntimeError("fixture")

    monkeypatch.setenv("LOKI_MEMORY_PROFILE", "8gb")
    monkeypatch.setattr(handler_mod, "_transcribe_with_stt", unavailable)
    monkeypatch.setattr(handler_mod, "call_llm_audio", lambda *_: pytest.fail("Unexpected LLM-audio fallback"))
    with pytest.raises(runtime_policy.OfflinePolicyError, match="Verify Moonshine"):
        handler_mod._transcribe_audio(b"synthetic audio", ".wav")


def test_8gb_profile_refuses_screen_frames(monkeypatch):
    monkeypatch.setenv("LOKI_MEMORY_PROFILE", "8gb")
    body = json.dumps({"jpeg_b64": "ZmFrZQ=="}).encode()
    h = object.__new__(handler_mod.LokiHandler)
    h.headers = {"Content-Length": str(len(body))}
    h.rfile = io.BytesIO(body)
    h.responses = []
    h._respond = lambda code, payload: h.responses.append((code, payload))
    h._handle_screen_frame()
    assert h.responses == [(403, {"status": "error", "message": "Vision is disabled on the 8 GB memory profile."})]


def test_readiness_reports_the_memory_profile(monkeypatch):
    monkeypatch.setenv("LOKI_MEMORY_PROFILE", "8gb")
    _, payload = readiness.readiness()
    assert payload["memory_profile"] == "8gb"
