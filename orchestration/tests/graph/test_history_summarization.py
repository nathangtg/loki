from __future__ import annotations

import copy

import pytest

import src.graph.config as config_mod
import src.graph.nodes.reason as reason_mod
from src.graph.history import is_summary_entry, summarize_if_needed


def _entries(n: int) -> list[dict]:
    return [{"action": "click", "target": f"btn{i}", "result": f"ok{i}"} for i in range(n)]


def test_no_summarization_below_threshold():
    history = _entries(4)
    assert summarize_if_needed(history, keep_recent=4, max_chars=600) is history


def test_older_entries_merge_into_single_summary_first():
    out = summarize_if_needed(_entries(10), keep_recent=4, max_chars=600)
    assert len(out) == 5
    assert is_summary_entry(out[0])
    assert sum(1 for e in out if is_summary_entry(e)) == 1
    assert "btn0" in out[0]["result"] and "btn5" in out[0]["result"]


def test_recent_entries_kept_verbatim_in_order_and_input_not_mutated():
    history = _entries(10)
    snapshot = copy.deepcopy(history)
    out = summarize_if_needed(history, keep_recent=4, max_chars=600)
    assert out[1:] == history[-4:]
    assert history == snapshot


def test_summary_capped_dropping_oldest_lines_first():
    out = summarize_if_needed(_entries(40), keep_recent=4, max_chars=100)
    text = out[0]["result"]
    assert len(text) <= 100
    assert "btn35" in text
    assert "btn0 " not in text


def test_summarization_is_idempotent_and_does_not_stack():
    once = summarize_if_needed(_entries(10), keep_recent=4, max_chars=600)
    assert summarize_if_needed(once, keep_recent=4, max_chars=600) is once
    grown = once + _entries(3)
    twice = summarize_if_needed(grown, keep_recent=4, max_chars=600)
    assert sum(1 for e in twice if is_summary_entry(e)) == 1
    assert len(twice) == 5
    assert "btn0" in twice[0]["result"]


def test_build_history_summary_prepends_earlier_block():
    summary = {"action": "summary", "target": "", "result": "click a -> ok\nnavigate b -> ok"}
    history = [summary, {"action": "click", "target": "c", "result": "ok"}]
    block, failed = reason_mod._build_history_summary(history)
    assert block.startswith("  EARLIER: click a -> ok; navigate b -> ok")
    assert "click c" in block
    assert failed == set()


def test_reason_node_persists_summarized_history(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(reason_mod, "call_llm", lambda *a, **k: '{"action":"read_page"}')
    monkeypatch.setattr(reason_mod, "grammar_for_step", lambda *a, **k: None)
    history = _entries(10)
    state = {
        "goal": "g",
        "plan": ["a", "b"],
        "plan_step": 1,
        "history": history,
        "current_url": "",
        "screen_elements": "",
        "page_text": "",
        "installed_apps": [],
    }
    out = reason_mod.reason_node(state)
    assert is_summary_entry(out["history"][0])
    assert out["history"][1:] == history[-config_mod.HISTORY_KEEP_RECENT :]
    assert "plan" not in out and "plan_step" not in out

    short = dict(state, history=_entries(2))
    assert "history" not in reason_mod.reason_node(short)


def test_salient_side_effects_and_failures_survive_truncation():
    history = [
        {"action": "navigate", "target": "https://example.com/report", "result": "Navigated"},
        {"action": "click", "target": "bad_btn", "result": "Error: element not found"},
        *[{"action": "click", "target": f"noise{i}", "result": f"ok{i}"} for i in range(15)],
        {"action": "read_page", "target": "Safari", "result": "Read 1200 chars"},
    ]
    out = summarize_if_needed(history, keep_recent=2, max_chars=180)
    text = out[0]["result"]
    assert len(text) <= 180
    assert "navigate https://example.com/report" in text
    assert "Error: element not found" in text
    assert "noise0 " not in text