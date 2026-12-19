from __future__ import annotations

import pytest

from src.inference import apple_fm, config, llm
from src.runtime_policy import OfflinePolicyError


def test_flatten_messages_splits_system_and_dialogue():
    system, prompt = apple_fm._flatten_messages(
        [
            {"role": "system", "content": "Be concise."},
            {"role": "user", "content": "What is 2+2?"},
        ]
    )
    assert system == "Be concise."
    assert prompt == "What is 2+2?"


def test_auto_backend_picks_apple_fm_when_available_and_falls_back_in_offline(monkeypatch):
    monkeypatch.setenv("LOKI_LLM_BACKEND", "auto")
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    monkeypatch.setattr(apple_fm, "probe_apple_fm", lambda: {"available": True})
    assert config._resolve_initial_backend({}) == "apple_fm"

    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", True)
    assert config._resolve_initial_backend({}) == "llamacpp"

    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    monkeypatch.setattr(apple_fm, "probe_apple_fm", lambda: {"available": False})
    assert config._resolve_initial_backend({}) == "llamacpp"


def test_call_llm_routes_to_apple_fm_and_blocks_in_strict_offline(monkeypatch):
    monkeypatch.setattr(llm, "LLM_BACKEND", "apple_fm")
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    monkeypatch.setattr(
        apple_fm,
        "chat",
        lambda messages, **kw: ('```json\n{"action": "done"}\n```', {"prompt_tokens": 12, "completion_tokens": 4}),
    )

    out = llm.call_llm("sys", "hi", json_format=True)
    assert out == '{"action":"done"}'

    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", True)
    with pytest.raises(OfflinePolicyError):
        llm.call_llm("sys", "hi")
