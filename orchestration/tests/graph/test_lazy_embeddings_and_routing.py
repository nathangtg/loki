from __future__ import annotations

import importlib

import numpy as np
import pytest

from src.audio.stt.speculative import SpeculativeStreamingEngine
from src.graph import builder
from src.inference import embeddings as vector_store


def test_apply_mrl_truncates_and_normalizes(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(vector_store, "_EMBED_DIM", 256)
    v1 = np.ones(768, dtype=np.float32) * 3.0
    out1 = vector_store._apply_mrl(v1)
    assert out1.shape == (256,)
    assert np.linalg.norm(out1) == pytest.approx(1.0, abs=1e-5)

    v2 = np.ones((4, 768), dtype=np.float32) * 2.0
    out2 = vector_store._apply_mrl(v2)
    assert out2.shape == (4, 256)
    for row in out2:
        assert np.linalg.norm(row) == pytest.approx(1.0, abs=1e-5)


def test_warmup_defers_embedding_model_load(monkeypatch: pytest.MonkeyPatch):
    warmup_mod = importlib.import_module("src.server.warmup")
    called: list[str] = []

    monkeypatch.setattr(warmup_mod, "_warmup_stt", lambda: called.append("stt"))
    monkeypatch.setattr(warmup_mod, "_warmup_system_tts", lambda: called.append("system_tts"))
    monkeypatch.setattr(warmup_mod, "_warmup_llm", lambda: called.append("llm"))
    monkeypatch.setattr(warmup_mod, "_warmup_apps", lambda: called.append("apps"))
    monkeypatch.setattr(warmup_mod, "_warmup_vectors", lambda: called.append("vectors"))
    monkeypatch.setattr(warmup_mod, "TTS_BACKEND", "system")

    warmup_mod.warmup()
    assert set(called) == {"stt", "system_tts", "llm", "apps"}


def test_graph_runs_skill_before_plan(monkeypatch: pytest.MonkeyPatch):
    order: list[str] = []

    def fake_skill(state):
        order.append("skill")
        if state.get("goal") == "handled":
            return {"done": True, "result": "ok"}
        return {}

    def fake_plan(state):
        order.append("plan")
        return {"done": True, "result": "chat ok"}

    monkeypatch.setattr(builder, "_COMPILED_GRAPH", None)
    monkeypatch.setattr(builder, "skill_node", fake_skill)
    monkeypatch.setattr(builder, "plan_node", fake_plan)

    graph = builder.build_loki_graph()
    out1 = graph.invoke({"goal": "handled"})
    assert out1["result"] == "ok"
    assert order == ["skill"]

    order.clear()
    out2 = graph.invoke({"goal": "chat"})
    assert out2["result"] == "chat ok"
    assert order == ["skill", "plan"]
    monkeypatch.setattr(builder, "_COMPILED_GRAPH", None)


def test_speculative_stt_lazy_loads_verifier():
    engine = SpeculativeStreamingEngine()
    loaded = {"draft": False, "verifier": False}

    class FakeSession:
        def start(self):
            pass

        def add_audio(self, samples):
            pass

        def finalize(self):
            return type("Draft", (), {"text": "open safari", "num_lines": 1})()

        def close(self):
            pass

    class FakeTranscriber:
        def transcribe_without_streaming(self, buf, sample_rate=16000):
            line = type("Line", (), {"text": "open safari verified"})()
            return type("Res", (), {"lines": [line]})()

    def load_draft():
        loaded["draft"] = True

    def load_verifier():
        loaded["verifier"] = True
        engine.verifier_adapter._transcriber = FakeTranscriber()

    engine.draft_adapter.load = load_draft
    engine.verifier_adapter.load = load_verifier
    engine.draft_adapter._transcriber = FakeTranscriber()
    engine.draft_adapter.create_session = lambda *a, **kw: FakeSession()

    # Monkeypatch is_loaded via _transcriber presence
    engine.draft_adapter._transcriber = None
    engine.verifier_adapter._transcriber = None

    def load_draft_full():
        loaded["draft"] = True
        engine.draft_adapter._transcriber = FakeTranscriber()

    engine.draft_adapter.load = load_draft_full

    engine.load()
    assert loaded["draft"] is True
    assert loaded["verifier"] is False
    assert engine.is_loaded is True

    sess = engine.create_session("s1", verification_policy="always")
    sess.add_audio([0.1] * 1600)
    res = sess.finalize()
    assert loaded["verifier"] is True
    assert res.text == "open safari verified"
