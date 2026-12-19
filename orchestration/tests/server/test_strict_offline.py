from __future__ import annotations

import hashlib
import importlib
import socket

import pytest

from src import runtime_policy
from src.graph import runner
from src.graph import prompt_utils
from src.graph.nodes.act import act_node
from src.inference import embeddings, llm
from src.inference.local_artifacts import require_verified_gguf
from src.server import handler
from src.server import readiness
from src.skills.base import Skill, SkillIntent
from src.tools import research_tools


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(runtime_policy, "_STRICT_OFFLINE", True)

    def deny_connect(*_args, **_kwargs):
        pytest.fail("Strict offline test attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", deny_connect)
    monkeypatch.setattr(socket, "getaddrinfo", deny_connect)


def test_direct_web_goal_is_blocked_without_replay_or_transport(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("An offline web goal reached a replay or backend")

    monkeypatch.setattr(runner, "_installed_apps", lambda: [])
    monkeypatch.setattr(runner, "_replay_known_macro", unexpected)
    monkeypatch.setattr(runner, "_replay_login_if_known", unexpected)
    monkeypatch.setattr(runner, "_record_outcome", unexpected)
    monkeypatch.setattr(research_tools.requests, "post", unexpected)
    outcome = runner.run_graph("Search the web for the weather in Kuala Lumpur.")
    assert outcome["status"] == "error"
    assert "Strict offline mode" in outcome["message"]
    with pytest.raises(runtime_policy.OfflinePolicyError):
        research_tools.web_search("offline fixture")


@pytest.mark.parametrize("action", ["navigate", "read_url", "open_app", "key_combo", "click", "write_content"])
def test_graph_blocks_unclassified_actions(action):
    result = act_node({"next_action": {"action": action}})
    assert result["done"]
    assert result["error"] == runtime_policy.OFFLINE_BLOCKED


def test_skill_classification_is_per_intent():
    skill = Skill(name="system_control", description="fixture", app_names=set())
    for name in ("get_system_volume", "set_wifi"):
        skill.add_intent(SkillIntent(name, "", handler=lambda _: "fixture result"))
    assert skill.execute("get_system_volume", {}) == "fixture result"
    with pytest.raises(runtime_policy.OfflinePolicyError):
        skill.execute("set_wifi", {})
    with pytest.raises(runtime_policy.OfflinePolicyError):
        Skill(name="shortcuts", description="fixture", app_names=set()).execute("run_shortcut", {})


def test_missing_or_tampered_gguf_fails_without_using_model_hub(monkeypatch, tmp_path):
    model = tmp_path / "fixture.gguf"
    contents = b"synthetic local artifact"
    digest = hashlib.sha256(contents).hexdigest()
    monkeypatch.setenv("LOKI_MODEL_PATH_SHA256", digest)
    monkeypatch.setattr(llm, "MODEL_PATH", "example.test/model-id")
    with pytest.raises(runtime_policy.OfflinePolicyError, match="existing local GGUF"):
        llm._build_base_llama_kwargs()
    model.write_bytes(contents)
    assert require_verified_gguf(str(model), "LOKI_MODEL_PATH") == str(model.resolve())
    model.write_bytes(contents + b"!")
    with pytest.raises(runtime_policy.OfflinePolicyError, match="failed SHA-256"):
        require_verified_gguf(str(model), "LOKI_MODEL_PATH")


def test_optional_model_paths_do_not_load(monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("An optional online loader was called")

    monkeypatch.setattr(prompt_utils, "embed_query", unexpected)
    monkeypatch.setattr(prompt_utils, "_get_compressor", unexpected)
    elements = ['[01] <button> "Cancel"', '[02] <button> "Apply"']
    assert prompt_utils.rank_elements(elements, "Click Apply", "", top_k=1) == elements[1:]
    text = "fixture " * 100
    assert prompt_utils.compress_page_text(text) == text
    with pytest.raises(runtime_policy.OfflinePolicyError, match="lexical ranking"):
        embeddings.get_embedding_model()
    with pytest.raises(runtime_policy.OfflinePolicyError, match="llamacpp"):
        llm._get_mlx_llm()


def test_audio_does_not_fall_back_when_local_stt_is_missing(monkeypatch):
    def unavailable(*_args):
        raise RuntimeError("fixture")

    monkeypatch.setattr(handler, "_transcribe_with_stt", unavailable)
    monkeypatch.setattr(handler, "call_llm_audio", lambda *_: pytest.fail("Unexpected STT fallback"))
    with pytest.raises(runtime_policy.OfflinePolicyError, match="Verify Moonshine"):
        handler._transcribe_audio(b"synthetic audio", ".wav")


def test_readiness_reports_failed_text_model_without_internal_paths(monkeypatch):
    monkeypatch.setattr(readiness, "_components", {})
    warmup = importlib.import_module("src.server.warmup")

    def missing(*_args, **_kwargs):
        raise runtime_policy.OfflinePolicyError("Set LOKI_MODEL_PATH to a verified GGUF.")

    monkeypatch.setattr(warmup, "call_llm", missing)
    warmup._warmup_llm()
    code, payload = readiness.readiness()
    assert code == 503
    assert payload["profile"] == "strict_offline"
    assert payload["components"]["text"] == {
        "state": "unavailable", "detail": "Set LOKI_MODEL_PATH to a verified GGUF.",
    }
