from __future__ import annotations

from pathlib import Path

import pytest

from src.graph import grammars
from src.graph.nodes import reason
from src.inference import llm
from src.tools.utils import ocr


def test_mmproj_decoupled_routing_in_call_llm(monkeypatch: pytest.MonkeyPatch):
    text_calls: list[str] = []
    mm_calls: list[str] = []

    class FakeLlama:
        def __init__(self, tag: str):
            self.tag = tag

        def create_chat_completion(self, **kwargs):
            (mm_calls if self.tag == "mm" else text_calls).append("called")
            return {
                "choices": [{"message": {"content": '{"action":"done","summary":"ok"}'}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }

    monkeypatch.setattr(llm, "LLM_BACKEND", "llamacpp")
    monkeypatch.setattr(llm, "MMPROJ_PATH", "/tmp/fake-mmproj.gguf")
    monkeypatch.setattr(llm, "_get_llm", lambda: FakeLlama("text"))
    monkeypatch.setattr(llm, "_get_mm_llm", lambda: FakeLlama("mm"))

    llm.call_llm("sys", "user")
    assert text_calls == ["called"]
    assert mm_calls == []

    llm.call_llm("sys", "user", images=["base64data"])
    assert mm_calls == ["called"]


def test_ocr_prefers_apple_vision_and_falls_back_to_vlm(monkeypatch: pytest.MonkeyPatch):
    vlm_calls: list[str] = []
    monkeypatch.setattr(ocr, "_run_apple_vision_ocr", lambda p: ["Line 1", "Line 2"])
    monkeypatch.setattr(ocr, "call_llm_vision", lambda **kw: vlm_calls.append("called") or "fallback")

    assert ocr.run_ocr(Path("/tmp/dummy.png")) == ["Line 1", "Line 2"]
    assert vlm_calls == []

    monkeypatch.setattr(ocr, "_run_apple_vision_ocr", lambda p: [])
    assert ocr.run_ocr(Path("/tmp/dummy.png")) == ["fallback"]
    assert vlm_calls == ["called"]


def test_constrain_index_grammar_is_order_independent():
    g1 = grammars._constrain_index_grammar(grammars.ACTION_GRAMMAR, ("[12]", "[03]", "[3]"))
    g2 = grammars._constrain_index_grammar(grammars.ACTION_GRAMMAR, ("[03]", "[12]", "[3]"))
    assert g1 == g2


def test_native_context_skips_app_list_when_app_already_open(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(reason.AppKnowledge, "format_for_prompt", lambda self, limit=40: "INSTALLED APPS:\n  - Notes")

    with_open_needed = reason._native_context({"goal": "Open Notes"}, "Open Notes", current_step="Open Notes")
    assert "INSTALLED APPS:" in with_open_needed

    intra_app = reason._native_context(
        {"goal": "Write a note", "_opened_app_name": "Notes"},
        "Write a note",
        current_step="Type the note body",
    )
    assert "INSTALLED APPS:" not in intra_app
