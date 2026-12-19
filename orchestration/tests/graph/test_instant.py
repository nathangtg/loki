from __future__ import annotations

import importlib
import sys
import threading
from types import SimpleNamespace

import pytest

from src import runtime_policy
from src.graph import instant, runner, telemetry
from src.graph.safety_gate import GateVerdict
from src.tools.utils.cgevent_poster import PostResult

act = importlib.import_module("src.graph.nodes.act")


@pytest.fixture(autouse=True)
def enable_instant(monkeypatch):
    monkeypatch.setenv("LOKI_INSTANT_COMMANDS", "1")
    monkeypatch.setattr(runtime_policy, "_STRICT_OFFLINE", False)


@pytest.mark.parametrize("goal", [
    "Can you open Calculator?",
    "Open Calculator?",
    "Open Calculator and Notes",
    "Open Calculator. Then open Notes.",
    "Do not open Calculator",
    "Open\nCalculator",
    "Open Calculator.app",
    "Scroll down twice",
    "Next tab in Firefox",
    "Close tab",
])
def test_non_exact_commands_are_not_matched(goal):
    assert instant.match_instant_command(goal) is None


def _unexpected(*args, **kwargs):
    pytest.fail("The instant command reached an unexpected action or fallback")


@pytest.fixture
def no_fallback(monkeypatch):
    monkeypatch.setattr(runner, "build_loki_graph", _unexpected)
    monkeypatch.setattr(runner, "_replay_known_macro", _unexpected)
    monkeypatch.setattr(act, "get_native_tools", _unexpected)


def test_calculator_uses_shared_gate_then_fixed_system_path(monkeypatch, no_fallback):
    events = []
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setenv("LOKI_EXECUTION_MODE", "background")
    monkeypatch.setattr(instant.subprocess, "run", lambda args, **_: events.append(args))

    def gate(action, decision, **_):
        events.append((action, decision["name"]))
        return GateVerdict("allow")

    monkeypatch.setattr(act, "evaluate_action", gate)
    steps = []
    result = runner.run_graph(" OPEN \tCalculator. ", on_step=lambda *step: steps.append(step))

    assert events == [
        ("open_app", "Calculator"),
        ["/usr/bin/open", "-g", "/System/Applications/Calculator.app"],
    ]
    assert result == {"status": "ok", "message": "Opened Calculator.", "turns": 0}
    assert steps == [("open_app", "Calculator", "Opened Calculator.")]
    trace = telemetry.last_run()
    assert trace.llm_calls == []
    assert "instant_command" in trace.stage_seconds()


def test_denied_command_does_not_dispatch_or_fall_back(monkeypatch, no_fallback):
    monkeypatch.setattr(instant, "_open_calculator", _unexpected)
    monkeypatch.setattr(act, "evaluate_action", lambda *a, **kw: GateVerdict("deny", "test restriction"))
    result = runner.run_graph("open calculator")
    assert result["status"] == "error"
    assert "test restriction" in result["message"]


def test_cancel_during_confirmation_does_not_dispatch(monkeypatch, no_fallback):
    monkeypatch.setattr(instant, "_open_calculator", _unexpected)
    monkeypatch.setattr(act, "evaluate_action", lambda *a, **kw: GateVerdict("confirm", prompt="Confirm?"))
    stop = threading.Event()

    def ask(_prompt):
        stop.set()
        return "yes"

    assert runner.run_graph("open calculator", ask_user=ask, cancel_event=stop)["status"] == "cancelled"


@pytest.mark.parametrize(("goal", "method", "arg"), [
    ("scroll down", "scroll", -3),
    ("scroll up", "scroll", 3),
    ("next tab", "key_combo", "control+tab"),
    ("previous tab", "key_combo", "control+shift+tab"),
])
def test_browser_commands_only_post_to_the_revalidated_pid(goal, method, arg, monkeypatch, no_fallback):
    events = []

    def post(arg, **kwargs):
        events.append((arg, kwargs))
        return PostResult(True, "pid-events")

    monkeypatch.setenv("LOKI_EXECUTION_MODE", "drive")
    monkeypatch.setattr(instant, "_focused_browser_pid", lambda: 123)
    monkeypatch.setattr(instant, "get_poster", lambda: SimpleNamespace(**{method: post}))
    assert runner.run_graph(goal)["status"] == "ok"
    assert events == [(arg, {"target_pid": 123, "mode": "background"})]


@pytest.mark.parametrize(("bundle_id", "trusted", "has_window", "active", "expected"), [
    ("com.apple.Safari", True, True, True, 123),
    ("com.google.Chrome", True, True, True, 123),
    ("org.example.browser", True, True, True, None),
    ("com.apple.Safari", False, True, True, None),
    ("com.apple.Safari", True, False, True, None),
    ("com.apple.Safari", True, True, False, None),
])
def test_browser_target_requires_allowlisted_active_window(bundle_id, trusted, has_window, active, expected, monkeypatch):
    app = SimpleNamespace(bundleIdentifier=lambda: bundle_id, processIdentifier=lambda: 123, isActive=lambda: active)
    workspace = SimpleNamespace(frontmostApplication=lambda: app)
    monkeypatch.setattr(instant, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace)))
    monkeypatch.setitem(sys.modules, "ApplicationServices", SimpleNamespace(
        AXIsProcessTrusted=lambda: trusted,
        AXUIElementCreateApplication=lambda pid: pid,
        AXUIElementSetMessagingTimeout=lambda *_: 0,
        AXUIElementCopyAttributeValue=lambda *_: (0, object()) if has_window else (-1, None),
        kAXFocusedWindowAttribute="AXFocusedWindow",
    ))
    assert instant._focused_browser_pid() == expected


def test_cancel_while_checking_browser_focus_does_not_post(monkeypatch, no_fallback):
    stop = threading.Event()

    def check_focus():
        stop.set()
        return 123

    monkeypatch.setattr(instant, "_focused_browser_pid", check_focus)
    monkeypatch.setattr(instant, "get_poster", _unexpected)
    assert runner.run_graph("next tab", cancel_event=stop)["status"] == "cancelled"


def test_missing_context_or_post_failure_does_not_fall_back(monkeypatch, no_fallback):
    monkeypatch.setattr(instant, "_focused_browser_pid", lambda: None)
    monkeypatch.setattr(instant, "get_poster", _unexpected)
    assert runner.run_graph("next tab")["status"] == "error"

    monkeypatch.setattr(instant, "_focused_browser_pid", lambda: 123)
    monkeypatch.setattr(instant, "get_poster", lambda: SimpleNamespace(
        key_combo=lambda *a, **kw: PostResult(False, "none", error="internal test detail"),
    ))
    assert runner.run_graph("next tab") == {
        "status": "error", "message": "Could not send the command to the focused browser.", "turns": 0,
    }


def test_opt_out_and_strict_offline_disable_the_fast_path(monkeypatch):
    monkeypatch.setenv("LOKI_INSTANT_COMMANDS", "0")
    assert instant.match_instant_command("open calculator") is None

    monkeypatch.setenv("LOKI_INSTANT_COMMANDS", "1")
    monkeypatch.setattr(runtime_policy, "_STRICT_OFFLINE", True)
    monkeypatch.setattr(instant, "_open_calculator", _unexpected)
    assert instant.match_instant_command("open calculator") is None
    assert act.act_node({"next_action": {"action": "open_app", "name": "Calculator"}}, instant=True)["error"] == runtime_policy.OFFLINE_BLOCKED
