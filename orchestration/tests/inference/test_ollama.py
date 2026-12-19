from __future__ import annotations

import json
import threading
from unittest.mock import MagicMock

import pytest

from src.inference import llm, ollama
from src.runtime_policy import OfflinePolicyError


def test_normalize_ollama_host_accepts_loopback_and_rejects_remote():
    assert ollama.normalize_ollama_host(None) == "http://127.0.0.1:11434"
    assert ollama.normalize_ollama_host("localhost:11434/") == "http://127.0.0.1:11434"
    assert ollama.normalize_ollama_host("http://127.0.0.1:12345") == "http://127.0.0.1:12345"

    for bad in (
        "http://example.com:11434",
        "https://127.0.0.1:11434",
        "http://192.168.1.5:11434",
        "http://user:pass@127.0.0.1:11434",
        "http://127.0.0.1:99999",
    ):
        with pytest.raises(ollama.OllamaError):
            ollama.normalize_ollama_host(bad)


def test_valid_ollama_tag():
    for good in ("gemma3:4b", "llama3.2:latest", "qwen2.5:7b-instruct-q4_K_M", "hf.co/unsloth/gemma-4:Q4_K_M"):
        assert ollama.valid_ollama_tag(good)
    for bad in ("", "   ", "../etc/passwd", "model name", "a//b", "-leading"):
        assert not ollama.valid_ollama_tag(bad)


def test_list_models_normalizes_and_sorts(monkeypatch):
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {
        "models": [
            {
                "name": "qwen2.5:7b",
                "size": 4_600_000_000,
                "digest": "sha256:bbb",
                "modified_at": "2026-12-19T00:00:00Z",
                "details": {"family": "qwen2", "parameter_size": "7.6B", "quantization_level": "Q4_K_M"},
            },
            {
                "name": "gemma3:4b",
                "size": 3_100_000_000,
                "digest": "sha256:aaa",
                "modified_at": "2026-12-18T00:00:00Z",
                "details": {"family": "gemma3", "parameter_size": "4.3B", "quantization_level": "Q4_K_M"},
            },
        ]
    }
    fake_sess = MagicMock()
    fake_sess.__enter__.return_value = fake_sess
    fake_sess.get.return_value = fake_resp
    monkeypatch.setattr(ollama, "_session", lambda: fake_sess)

    models = ollama.list_models("http://127.0.0.1:11434")
    assert [m["name"] for m in models] == ["gemma3:4b", "qwen2.5:7b"]
    assert models[0]["parameter_size"] == "4.3B"
    assert models[0]["quantization_level"] == "Q4_K_M"
    assert models[0]["size_bytes"] == 3_100_000_000


def test_chat_passes_json_format_and_images_and_returns_usage(monkeypatch):
    captured = {}

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "message": {"role": "assistant", "content": '{"action":"done"}'},
        "prompt_eval_count": 42,
        "eval_count": 11,
    }

    def fake_post(url, json=None, timeout=None, proxies=None):
        captured["url"] = url
        captured["body"] = json
        return fake_resp

    fake_sess = MagicMock()
    fake_sess.__enter__.return_value = fake_sess
    fake_sess.post.side_effect = fake_post
    monkeypatch.setattr(ollama, "_session", lambda: fake_sess)

    content, usage = ollama.chat(
        "gemma3:4b",
        [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}],
        json_format=True,
        images=["data:image/jpeg;base64,QUJD"],
    )
    assert content == '{"action":"done"}'
    assert usage == {"prompt_tokens": 42, "completion_tokens": 11}
    assert captured["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured["body"]["format"] == "json"
    assert captured["body"]["messages"][-1]["images"] == ["QUJD"]


def test_pull_model_blocked_in_strict_offline(monkeypatch):
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", True)
    with pytest.raises(OfflinePolicyError):
        ollama.pull_model("gemma3:4b")


def test_pull_model_streams_progress_and_supports_cancel(monkeypatch):
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    lines = [
        json.dumps({"status": "pulling manifest"}),
        json.dumps({"status": "pulling layer", "digest": "sha256:123", "completed": 50, "total": 100}),
        json.dumps({"status": "success"}),
    ]
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.iter_lines.return_value = iter(lines)

    fake_sess = MagicMock()
    fake_sess.__enter__.return_value = fake_sess
    fake_sess.post.return_value = fake_resp
    monkeypatch.setattr(ollama, "_session", lambda: fake_sess)

    seen = []
    last = ollama.pull_model("gemma3:4b", on_progress=seen.append)
    assert len(seen) == 3
    assert seen[1]["completed"] == 50
    assert last["status"] == "success"

    # Cancellation
    cancel_ev = threading.Event()
    fake_resp.iter_lines.return_value = iter(lines)

    def cancel_after_first(_update):
        cancel_ev.set()

    with pytest.raises(ollama.OllamaPullCancelled):
        ollama.pull_model("gemma3:4b", on_progress=cancel_after_first, cancel_event=cancel_ev)


def test_llm_call_routes_to_ollama_and_respects_strict_offline(monkeypatch):
    monkeypatch.setattr(llm, "LLM_BACKEND", "ollama")
    monkeypatch.setattr(llm, "OLLAMA_MODEL", "gemma3:4b")
    monkeypatch.setattr(llm, "OLLAMA_HOST", "http://127.0.0.1:11434")
    monkeypatch.setattr(llm, "_ollama_loaded_model", None)
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    monkeypatch.setattr(ollama, "chat", lambda *a, **kw: ('{"ok": true}', {"prompt_tokens": 5, "completion_tokens": 3}))

    result = llm.call_llm("sys", "user", json_format=True)
    assert result == '{"ok":true}'
    assert llm.is_llm_loaded()

    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", True)
    with pytest.raises(OfflinePolicyError):
        llm.call_llm("sys", "user")
