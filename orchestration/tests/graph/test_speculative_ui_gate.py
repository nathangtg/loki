from __future__ import annotations

import pytest

from src.graph.nodes import reason as reason_mod
from src.graph.prompt_utils import propose_speculative_click


def test_speculative_click_hits_unique_high_margin_target():
    elements = (
        '[00] <button> "Dashboard"\n'
        '[01] <button> "Profile"\n'
        '[03] <a> "Fees Summary"\n'
        '[04] <button> "Logout"'
    )
    action = propose_speculative_click(elements, "Click Fees Summary", "Check my Fees Summary")
    assert action == {"action": "click", "target": "[03]"}


def test_speculative_click_abstains_on_ambiguous_duplicates():
    elements = '[00] <button> "Save"\n[01] <button> "Save"'
    assert propose_speculative_click(elements, "Click Save", "Save the draft") is None


def test_speculative_click_skips_typing_and_navigation_steps():
    elements = '[00] <textfield> "Search"\n[01] <button> "Search"'
    assert propose_speculative_click(elements, "Type weather in Search", "Search weather") is None
    assert propose_speculative_click(elements, "Click then navigate to Settings", "Open settings") is None


def test_reason_node_uses_speculative_gate_and_escalates_on_failure(monkeypatch: pytest.MonkeyPatch):
    llm_calls: list[str] = []

    def fake_llm(*args, **kwargs):
        llm_calls.append("called")
        return '{"action":"click","target":"[03]"}'

    monkeypatch.setattr(reason_mod, "call_llm", fake_llm)
    monkeypatch.setattr(reason_mod, "SPECULATIVE_UI_GATE", True)

    base_state = {
        "goal": "Check Fees Summary",
        "plan": ["Click Fees Summary"],
        "plan_step": 0,
        "turn": 0,
        "history": [],
        "current_url": "https://portal.example.com/home",
        "page_title": "Home",
        "screen_elements": '[00] <a> "Dashboard"\n[03] <a> "Fees Summary"',
    }

    # Turn 0: 0 LLM calls via speculative gate
    out = reason_mod.reason_node(base_state)
    assert out["next_action"] == {"action": "click", "target": "[03]"}
    assert llm_calls == []

    # Turn 1 after failure: escalates to LLM
    retry_state = {
        **base_state,
        "turn": 1,
        "history": [{"action": "click", "target": "[03]", "result": "Error: could not click"}],
    }
    out_retry = reason_mod.reason_node(retry_state)
    assert out_retry["next_action"] == {"action": "click", "target": "[03]"}
    assert llm_calls == ["called"]
