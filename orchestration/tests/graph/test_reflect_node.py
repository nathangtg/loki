from __future__ import annotations

import json

import pytest

import src.graph.nodes.reflect as reflect_mod


@pytest.fixture(autouse=True)
def _fakes(monkeypatch):
    monkeypatch.setattr(reflect_mod, "humanize_goal_completion", lambda goal, history=None: f"HUMAN({goal})")
    monkeypatch.setattr(reflect_mod, "synthesize_answer_or_complete", lambda state, history: "SYNTH")
    monkeypatch.setattr(reflect_mod, "load_grammar", lambda text: None)


def _llm(monkeypatch, payload):
    calls: list[tuple] = []

    def fake(system, prompt, **kwargs):
        calls.append((system, prompt, kwargs))
        if isinstance(payload, Exception):
            raise payload
        return json.dumps(payload)

    monkeypatch.setattr(reflect_mod, "call_llm", fake)
    return calls


def _no_llm(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("call_llm must not run")

    monkeypatch.setattr(reflect_mod, "call_llm", boom)


def _state(history, plan=("one", "two", "three"), plan_step=0, goal="do a thing", **extra):
    return {"goal": goal, "history": list(history), "plan": list(plan), "plan_step": plan_step, **extra}


def _h(action, result="ok", target="t"):
    return {"action": action, "target": target, "result": result}


def test_done_or_empty_history_changes_nothing(monkeypatch):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h("click")], done=True)) == {}
    assert reflect_mod.reflect_node(_state([])) == {}


def test_single_step_open_app_ends_the_run(monkeypatch):
    _no_llm(monkeypatch)
    out = reflect_mod.reflect_node(_state([_h("open_app", "Opened Notes")], plan=["Open Notes"], goal="Open Notes"))
    assert out == {"done": True, "result": "HUMAN(Open Notes)"}


def test_single_step_open_app_with_more_to_do_uses_the_normal_final_step_rule(monkeypatch):
    _no_llm(monkeypatch)
    out = reflect_mod.reflect_node(
        _state([_h("open_app", "Opened Notes")], plan=["Open Notes"], goal="Open Notes and search cats")
    )
    assert out == {"done": True, "result": "SYNTH", "step_statuses": ["done"]}


def test_open_app_error_in_single_step_plan_is_a_failure_not_a_completion(monkeypatch):
    _no_llm(monkeypatch)
    out = reflect_mod.reflect_node(_state([_h("open_app", "Error: not found")], plan=["Open Notes"], goal="Open Notes"))
    assert out == {}


@pytest.mark.parametrize("action", ["wait", "read_page", "scroll", "key_combo"])
def test_fast_continue_actions_change_nothing(monkeypatch, action):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h(action, "Error: odd")])) == {}


def test_one_failure_retries_without_the_llm(monkeypatch):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h("click", "ok"), _h("click", "Error: no element")])) == {}


def test_two_consecutive_failures_ask_the_llm_to_adjust_the_plan(monkeypatch):
    calls = _llm(monkeypatch, {"adjust": "insert", "new_steps": ["Press Cmd+N"], "step_complete": False, "goal_complete": False})
    history = [_h("click", "ok"), _h("click", "Error: no element", "[01]"), _h("click", "could not find [01]", "[01]")]
    out = reflect_mod.reflect_node(_state(history, plan_step=1))
    assert out == {"plan": ["one", "two", "Press Cmd+N", "three"], "plan_step": 2}
    system, prompt, kwargs = calls[0]
    assert system == reflect_mod.REFLECT_SYSTEM
    assert "GOAL: do a thing" in prompt and "CURRENT STEP (2/3): two" in prompt
    assert "- click: [01] -> Error: no element" in prompt
    assert kwargs["num_predict"] == 256 and kwargs["temperature"] == 0.0


def test_llm_can_declare_the_goal_complete(monkeypatch):
    _llm(monkeypatch, {"adjust": "skip", "new_steps": [], "goal_complete": True})
    history = [_h("click", "Error: a"), _h("click", "Error: b")]
    out = reflect_mod.reflect_node(_state(history, plan=["only"], plan_step=0))
    assert out == {"plan": ["only"], "plan_step": 0, "done": True, "result": "SYNTH"}


@pytest.mark.parametrize("payload", [{}, RuntimeError("model down")])
def test_unusable_llm_answer_falls_back_to_retrying(monkeypatch, payload):
    _llm(monkeypatch, payload)
    assert reflect_mod.reflect_node(_state([_h("click", "Error: a"), _h("click", "Error: b")])) == {}


def test_failures_without_a_plan_never_call_the_llm(monkeypatch):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h("click", "Error: a"), _h("click", "Error: b")], plan=[])) == {}


def test_only_the_last_four_actions_count_toward_consecutive_failures(monkeypatch):
    _no_llm(monkeypatch)
    history = [_h("click", "Error: a"), _h("click", "Error: b"), _h("click", "ok"), _h("click", "Error: c")]
    assert reflect_mod.reflect_node(_state(history)) == {}


@pytest.mark.parametrize("action", ["open_app", "navigate", "click", "type_content", "web_search", "read_url", "write_content"])
def test_successful_action_advances_to_the_next_step(monkeypatch, action):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h(action)], plan_step=0)) == {
        "plan_step": 1,
        "step_statuses": ["done", "active", "pending"],
    }


def test_type_text_advances_only_after_pressing_return(monkeypatch):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h("type_text", "typed hi and pressed return")], plan_step=1)) == {
        "plan_step": 2,
        "step_statuses": ["done", "done", "active"],
    }
    assert reflect_mod.reflect_node(_state([_h("type_text", "typed hi")], plan_step=1)) == {}


def test_success_on_the_last_step_finishes_the_run(monkeypatch):
    _no_llm(monkeypatch)
    out = reflect_mod.reflect_node(_state([_h("click")], plan_step=2))
    assert out == {"done": True, "result": "SYNTH", "step_statuses": ["done", "done", "done"]}


def test_last_step_that_needs_a_spoken_answer_keeps_going(monkeypatch):
    _no_llm(monkeypatch)
    out = reflect_mod.reflect_node(_state([_h("click")], plan_step=2, goal="Tell me a fun fact"))
    assert out == {}


def test_success_without_a_plan_or_with_an_unknown_action_changes_nothing(monkeypatch):
    _no_llm(monkeypatch)
    assert reflect_mod.reflect_node(_state([_h("click")], plan=[])) == {}
    assert reflect_mod.reflect_node(_state([_h("mystery")])) == {}


def test_detect_alternating_read_page_cycle_completes_with_answer(monkeypatch):
    monkeypatch.setattr(reflect_mod, "synthesize_answer_or_complete", lambda state, history: "Summary from page")
    history = [
        {"action": "click", "target": "[40]", "result": "Pressed Read"},
        {"action": "read_page", "target": "", "result": "Read Safari page (3500 chars)"},
        {"action": "click", "target": "[40]", "result": "Pressed Read"},
        {"action": "read_page", "target": "", "result": "Read Safari page (3500 chars)"},
    ]
    state = {
        "goal": "What is this page about?",
        "history": history,
        "plan": ["Read the page"],
        "plan_step": 0,
        "page_text": "Doctor Strange is a 2016 film.",
    }
    out = reflect_mod.reflect_node(state)
    assert out["done"] is True
    assert out["result"] == "Summary from page"


def test_detect_repeated_single_action_loop_stops_but_allows_scroll(monkeypatch):
    monkeypatch.setattr(reflect_mod, "_recover_with_llm", lambda *a, **kw: None)

    # Repeated click x3 triggers loop breaker.
    click_hist = [
        {"action": "click", "target": "[12]", "result": "Pressed Next"},
        {"action": "click", "target": "[12]", "result": "Pressed Next"},
        {"action": "click", "target": "[12]", "result": "Pressed Next"},
    ]
    out_click = reflect_mod.reflect_node({"goal": "open item", "history": click_hist, "plan": ["open"], "plan_step": 0})
    assert out_click["done"] is True
    assert "repeating" in out_click["result"].lower()

    # Repeated scroll x3 is allowed (fast-continue).
    scroll_hist = [
        {"action": "scroll", "target": "down", "result": "Scrolled"},
        {"action": "scroll", "target": "down", "result": "Scrolled"},
        {"action": "scroll", "target": "down", "result": "Scrolled"},
    ]
    out_scroll = reflect_mod.reflect_node({"goal": "scroll down", "history": scroll_hist, "plan": ["scroll"], "plan_step": 0})
    assert out_scroll == {}


def test_detect_noop_click_stagnation_triggers_recovery(monkeypatch):
    called = []
    monkeypatch.setattr(
        reflect_mod,
        "_recover_with_llm",
        lambda state, plan, step, history, heading="": called.append(heading) or {"plan": plan, "plan_step": 0},
    )
    history = [
        {"action": "click", "target": "[05]", "result": "Pressed Tab"},
        {"action": "click", "target": "[05]", "result": "Pressed Tab"},
    ]
    state = {
        "goal": "switch tab",
        "history": history,
        "plan": ["switch tab"],
        "plan_step": 0,
        "ui_delta_summary": "0 structural UI changes since last action",
    }
    reflect_mod.reflect_node(state)
    assert called and "no-op click" in called[0].lower()


def test_step_statuses_advance_and_emit_plan_status():
    emitted: list[tuple[str, str]] = []
    state = {
        "goal": "open safari and read page",
        "plan": ["Open Safari", "Click link", "Read page"],
        "plan_step": 0,
        "history": [{"action": "open_app", "target": "Safari", "result": "Opened Safari"}],
        "on_message": lambda kind, body: emitted.append((kind, body)),
    }
    out = reflect_mod.reflect_node(state)
    assert out["plan_step"] == 1
    assert out["step_statuses"] == ["done", "active", "pending"]
    assert emitted and emitted[0][0] == "plan_status"
