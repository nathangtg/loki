from __future__ import annotations

import json

import pytest

import src.graph.nodes.skill as skill_mod


class _Skill:
    def __init__(self, name: str, app_names: set[str], result: str = "done it", fail: bool = False):
        self.name = name
        self.app_names = app_names
        self.result = result
        self.fail = fail
        self.calls: list[tuple[str, dict]] = []
        self.matcher = None
        self.match_order = 100

    def describe(self) -> str:
        return f"skill {self.name}"

    def execute(self, intent: str, params: dict) -> str:
        self.calls.append((intent, params))
        if self.fail:
            raise RuntimeError("boom")
        return self.result


def _install(monkeypatch: pytest.MonkeyPatch, *skills: _Skill) -> None:
    monkeypatch.setattr(skill_mod, "all_skills", lambda: list(skills))
    monkeypatch.setattr(skill_mod, "find_skill_by_name", lambda name: next((s for s in skills if s.name == name), None))
    monkeypatch.setattr(skill_mod, "ensure_builtin_skills_loaded", lambda: None)
    monkeypatch.setattr(skill_mod, "iter_goal_matches", lambda goal, only=None: iter(()))


def _llm(monkeypatch: pytest.MonkeyPatch, payload: dict | Exception) -> list[tuple]:
    calls: list[tuple] = []

    def fake(system, prompt, **kwargs):
        calls.append((system, prompt, kwargs))
        if isinstance(payload, Exception):
            raise payload
        return json.dumps(payload)

    monkeypatch.setattr(skill_mod, "call_llm", fake)
    return calls


def _state(goal: str, **extra) -> dict:
    return {"goal": goal, "plan": [goal], "history": [], "installed_apps": [], "on_step": None, **extra}


def test_llm_choice_is_executed_and_recorded(monkeypatch):
    notes = _Skill("notes", {"notes"}, result="Note created.")
    _install(monkeypatch, notes)
    calls = _llm(monkeypatch, {"skill": "notes", "intent": "create_note", "params": {"title": "Groceries"}})
    steps: list[tuple] = []

    out = skill_mod.skill_node(
        _state("Create a note in Notes called Groceries", on_step=lambda *a: steps.append(a), history=[{"action": "x"}])
    )

    assert out == {
        "done": True,
        "result": "Note created.",
        "history": [{"action": "x"}, {"action": "create_note", "target": "notes", "result": "Note created."}],
    }
    assert notes.calls == [("create_note", {"title": "Groceries"})]
    assert steps == [("create_note", "notes", "Note created.")]
    assert "AVAILABLE SKILLS:\nskill notes" in calls[0][1]
    assert calls[0][2]["num_predict"] == 256 and calls[0][2]["temperature"] == 0.0


def test_on_step_gets_a_truncated_result_and_its_errors_are_ignored(monkeypatch):
    notes = _Skill("notes", {"notes"}, result="x" * 300)
    _install(monkeypatch, notes)
    _llm(monkeypatch, {"skill": "notes", "intent": "create_note", "params": {}})
    seen: list[str] = []

    def on_step(intent, skill, result):
        seen.append(result)
        raise RuntimeError("ui gone")

    out = skill_mod.skill_node(_state("Create a note in Notes", on_step=on_step))
    assert out["done"] is True and out["result"] == "x" * 300
    assert seen == ["x" * 120]


@pytest.mark.parametrize(
    "payload",
    [
        {"skill": "none", "intent": "none", "params": {}},
        {"skill": "notes", "intent": "none", "params": {}},
        {"skill": "", "intent": "create_note", "params": {}},
        {"skill": "ghost", "intent": "create_note", "params": {}},
        RuntimeError("model unavailable"),
    ],
)
def test_no_usable_llm_decision_returns_nothing(monkeypatch, payload):
    notes = _Skill("notes", {"notes"})
    _install(monkeypatch, notes)
    _llm(monkeypatch, payload)
    assert skill_mod.skill_node(_state("Create a note in Notes")) == {}
    assert notes.calls == []


def test_a_failing_skill_returns_nothing(monkeypatch):
    notes = _Skill("notes", {"notes"}, fail=True)
    _install(monkeypatch, notes)
    _llm(monkeypatch, {"skill": "notes", "intent": "create_note", "params": {}})
    assert skill_mod.skill_node(_state("Create a note in Notes")) == {}


def test_no_candidate_skills_means_no_llm_call(monkeypatch):
    _install(monkeypatch, _Skill("notes", {"notes"}))
    calls = _llm(monkeypatch, {"skill": "notes", "intent": "x", "params": {}})
    assert skill_mod.skill_node(_state("Tell me about my day")) == {}
    assert calls == []


def test_direct_web_search_runs_the_web_search_skill_without_the_llm(monkeypatch):
    web = _Skill("web_search", {"safari"}, result="Opened results.")
    _install(monkeypatch, web)
    calls = _llm(monkeypatch, {"skill": "none", "intent": "none", "params": {}})
    out = skill_mod.skill_node(_state("search up cats on Safari"))
    assert web.calls == [("search_web", {"query": "cats"})]
    assert out["history"] == [{"action": "search_web", "target": "cats", "result": "Opened results."}]
    assert calls == []


def test_safari_status_question_describes_open_tabs(monkeypatch):
    web = _Skill("web_search", {"safari"}, result="Two tabs.")
    _install(monkeypatch, web)
    _llm(monkeypatch, {"skill": "none", "intent": "none", "params": {}})
    out = skill_mod.skill_node(_state("What is open on my Safari right now?"))
    assert web.calls == [("describe_open_tabs", {})]
    assert out["history"][-1] == {"action": "describe_open_tabs", "target": "Safari", "result": "Two tabs."}


def test_a_failed_direct_route_falls_through_to_the_llm_path(monkeypatch):
    web = _Skill("web_search", {"safari"}, fail=True)
    _install(monkeypatch, web)
    calls = _llm(monkeypatch, {"skill": "none", "intent": "none", "params": {}})
    assert skill_mod.skill_node(_state("search up cats on Safari")) == {}
    assert len(calls) == 1


def test_matcher_hit_runs_before_the_llm(monkeypatch):
    mail = _Skill("mail", {"mail"}, result="3 unread")
    _install(monkeypatch, mail)
    monkeypatch.setattr(skill_mod, "iter_goal_matches", lambda goal, only=None: iter([(mail, "list_unread", {})]))
    calls = _llm(monkeypatch, {"skill": "none", "intent": "none", "params": {}})
    out = skill_mod.skill_node(_state("How many unread emails do I have?"))
    assert out["result"] == "3 unread" and calls == []


def test_info_question_about_an_installed_app_skips_discovery(monkeypatch):
    _install(monkeypatch)
    discovered: list[str] = []
    monkeypatch.setattr(skill_mod, "discover_skill_for_app", lambda app: discovered.append(app))
    calls = _llm(monkeypatch, {"skill": "none", "intent": "none", "params": {}})
    out = skill_mod.skill_node(_state("What is in Preview right now?", installed_apps=["Preview.app"]))
    assert out == {} and discovered == [] and calls == []


def test_a_mentioned_installed_app_gets_a_discovered_skill(monkeypatch):
    _install(monkeypatch)
    preview = _Skill("preview", {"preview"}, result="Exported.")
    monkeypatch.setattr(skill_mod, "discover_skill_for_app", lambda app: preview if app == "Preview" else None)
    _llm(monkeypatch, {"skill": "preview", "intent": "export", "params": {"path": "/tmp/x"}})
    out = skill_mod.skill_node(_state("Export my document with Preview", installed_apps=["Preview.app"]))
    assert out["result"] == "Exported." and preview.calls == [("export", {"path": "/tmp/x"})]
