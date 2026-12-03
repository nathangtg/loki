from __future__ import annotations

import pytest

import src.graph.nodes.act as act_mod


class _Memory:
    records: list[tuple] = []

    def record_action(self, *args):
        type(self).records.append(args)


class _Wait:
    def __init__(self):
        self.calls: list[str] = []

    def _run(self, seconds: str) -> str:
        self.calls.append(seconds)
        return f"waited {seconds}"


@pytest.fixture
def env(monkeypatch):
    wait = _Wait()
    _Memory.records = []
    monkeypatch.setattr(act_mod, "get_native_tools", lambda: {"wait": wait})
    monkeypatch.setattr(act_mod, "SessionMemory", _Memory)
    return wait


def _state(decision, **extra):
    return {"next_action": decision, "history": [{"action": "earlier"}], "screen_elements": "", **extra}


def test_unknown_action_is_reported_and_recorded(env):
    out = act_mod.act_node(_state({"action": "dance"}))
    assert out["history"][-1] == {"action": "dance", "target": "", "result": "Unknown action: dance"}
    assert out["history"][0] == {"action": "earlier"}


def test_missing_action_defaults_to_done(env):
    out = act_mod.act_node(_state({"summary": "All finished"}))
    assert out["result"] == "All finished"
    assert out["history"][-1]["action"] == "done" and out["history"][-1]["result"] == "All finished"


def test_fail_uses_the_reason_and_defaults_to_finished(env):
    assert act_mod.act_node(_state({"action": "fail", "reason": "no luck"}))["result"] == "no luck"
    assert act_mod.act_node(_state({"action": "done"}))["result"] == "Finished"


def test_wait_runs_the_wait_tool(env):
    out = act_mod.act_node(_state({"action": "wait", "seconds": 3}))
    assert env.calls == ["3"] and out["history"][-1]["result"] == "waited 3"
    act_mod.act_node(_state({"action": "wait"}))
    assert env.calls == ["3", "2"]


def test_handler_error_becomes_an_error_result(env, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("tool exploded")

    monkeypatch.setattr(act_mod, "_handle_scroll", boom)
    out = act_mod.act_node(_state({"action": "scroll", "direction": "down"}))
    assert out["history"][-1]["result"] == "Error: tool exploded"
    assert out["history"][-1]["target"] == "down"


@pytest.mark.parametrize(
    "action,handler,decision",
    [
        ("click", "_handle_click", {"target": "[01]"}),
        ("read_page", "_handle_read_page", {}),
        ("web_search", "_handle_web_search", {"query": "cats"}),
        ("read_url", "_handle_read_url", {"url": "https://a.test"}),
        ("write_content", "_handle_write_content", {"destination": "notes"}),
        ("type_text", "_handle_type_text", {"selector": "[01]", "text": "hi"}),
        ("type_content", "_handle_type_content", {"description": "d"}),
        ("key_combo", "_handle_key_combo", {"combo": "cmd+n"}),
        ("open_app", "_handle_open_app", {"name": "Notes"}),
        ("scroll", "_handle_scroll", {"direction": "down"}),
        ("ask_user", "_handle_ask_user", {"question": "which?"}),
    ],
)
def test_each_action_reaches_its_handler(env, monkeypatch, action, handler, decision):
    seen: list[str] = []
    monkeypatch.setattr(act_mod, handler, lambda *a, **k: seen.append(handler) or f"{action} handled")
    out = act_mod.act_node(_state({"action": action, **decision}))
    assert seen == [handler]
    assert out["history"][-1]["action"] == action and out["history"][-1]["result"] == f"{action} handled"


def test_navigate_that_is_blocked_returns_early_without_notifying(env, monkeypatch):
    monkeypatch.setattr(act_mod, "_handle_navigate", lambda *a, **k: ("Blocked: no browser", True))
    messages: list[tuple] = []
    steps: list[tuple] = []
    out = act_mod.act_node(
        _state(
            {"action": "navigate", "url": "https://a.test"},
            on_message=lambda *a: messages.append(a),
            on_step=lambda *a: steps.append(a),
        )
    )
    assert out["history"][-1] == {"action": "navigate", "target": "https://a.test", "result": "Blocked: no browser"}
    assert "result" not in out and messages == [] and steps == [] and _Memory.records == []


def test_navigate_that_succeeds_is_recorded_normally(env, monkeypatch):
    monkeypatch.setattr(act_mod, "_handle_navigate", lambda *a, **k: ("Opened", False))
    out = act_mod.act_node(_state({"action": "navigate", "url": "https://a.test"}))
    assert out["history"][-1] == {"action": "navigate", "target": "https://a.test", "result": "Opened", "url": "https://a.test"}
    assert _Memory.records == [("graph", "navigate", "https://a.test", "Opened")]


def test_notifications_and_memory(env, monkeypatch):
    monkeypatch.setattr(act_mod, "_handle_click", lambda *a, **k: "y" * 300)
    messages, steps = [], []
    out = act_mod.act_node(
        _state(
            {"action": "click", "target": "[01]"},
            on_message=lambda *a: messages.append(a),
            on_step=lambda *a: steps.append(a),
            screen_elements='[01] button "Save"',
        )
    )
    assert out["history"][-1]["result"] == "y" * 200
    assert steps == [("click", "[01]", "y" * 120)]
    assert messages == [("step", act_mod._human_label("click", {"action": "click", "target": "[01]"}, '[01] button "Save"'))]
    assert _Memory.records == [("graph", "click", "[01]", "y" * 200)]


def test_ask_user_sends_no_step_message(env, monkeypatch):
    monkeypatch.setattr(act_mod, "_handle_ask_user", lambda *a, **k: "answered")
    messages: list[tuple] = []
    act_mod.act_node(_state({"action": "ask_user", "question": "which?"}, on_message=lambda *a: messages.append(a)))
    assert messages == []


def test_failing_callbacks_and_memory_do_not_break_the_node(env, monkeypatch):
    class _BadMemory:
        def record_action(self, *a):
            raise RuntimeError("db locked")

    def bad(*a):
        raise RuntimeError("ui gone")

    monkeypatch.setattr(act_mod, "SessionMemory", _BadMemory)
    out = act_mod.act_node(_state({"action": "wait"}, on_step=bad))
    assert out["history"][-1]["result"] == "waited 2"


@pytest.mark.parametrize(
    "decision,expected",
    [
        ({"action": "x", "url": "u", "target": "t", "name": "n", "query": "q", "text": "tx", "description": "d", "combo": "c", "direction": "dir"}, "u"),
        ({"action": "x", "target": "t", "name": "n", "query": "q"}, "t"),
        ({"action": "x", "name": "n", "query": "q"}, "n"),
        ({"action": "x", "query": "q", "text": "tx"}, "q"),
        ({"action": "x", "text": "tx" * 50, "description": "d"}, ("tx" * 50)[:60]),
        ({"action": "x", "description": "d" * 80, "combo": "c"}, "d" * 60),
        ({"action": "x", "combo": "c", "direction": "dir"}, "c"),
        ({"action": "x", "direction": "dir"}, "dir"),
        ({"action": "x"}, ""),
    ],
)
def test_target_label_precedence(env, decision, expected):
    out = act_mod.act_node(_state(decision))
    assert out["history"][-1]["target"] == expected


def test_optional_history_fields_are_added_only_when_present(env, monkeypatch):
    monkeypatch.setattr(act_mod, "_handle_type_text", lambda *a, **k: "typed")
    entry = act_mod.act_node(_state({"action": "type_text", "selector": "[01]", "text": "hello"}))["history"][-1]
    assert entry == {"action": "type_text", "target": "hello", "result": "typed", "selector": "[01]", "text": "hello"}
    bare = act_mod.act_node(_state({"action": "key_combo", "combo": "return"}))["history"][-1]
    assert set(bare) == {"action", "target", "result"}


@pytest.mark.parametrize(
    "decision,result",
    [
        ({"action": "type_text", "selector": "[01]", "text": "{{password}}"}, "typed"),
        ({"action": "type_text", "selector": "Password field", "text": "hunter2"}, "typed"),
        ({"action": "type_text", "selector": "[02]", "text": "hunter2"}, "typed ••••••••"),
    ],
)
def test_secrets_never_reach_the_history(env, monkeypatch, decision, result):
    monkeypatch.setattr(act_mod, "_handle_type_text", lambda *a, **k: result)
    entry = act_mod.act_node(_state(decision))["history"][-1]
    assert entry["text"] == "{{password}}" and entry["target"] == "{{password}}"
    assert "hunter2" not in str(entry)
    assert _Memory.records[-1][2] == "{{password}}"
