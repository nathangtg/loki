from __future__ import annotations

import pytest

import src.graph.runner as runner_mod

DOMAIN = "portal.example.com"
LOGIN_PLAYBOOK = {"login": [{"action": "click", "target": "Sign in"}]}


class _Memory:
    def __init__(self, logged_in: dict[str, str] | None = None):
        self.logged_in = dict(logged_in or {})
        self.commands: list[str] = []
        self.current_url = ""
        self.current_page_title = ""

    def record_command(self, goal: str) -> None:
        self.commands.append(goal)

    def get_state_only(self) -> str:
        return "SESSION-CONTEXT"


class _Graph:
    def __init__(self, final: dict):
        self.final = final
        self.invocations: list[tuple[dict, dict]] = []

    def invoke(self, state: dict, config: dict | None = None) -> dict:
        self.invocations.append((state, config or {}))
        return self.final


class _Harness:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, final: dict | None = None, memory: _Memory | None = None):
        self.memory = memory or _Memory()
        self.graph = _Graph(final if final is not None else {"result": "done", "turn": 3})
        self.macro_replays: list[dict] = []
        self.login_replays: list[tuple[dict, dict]] = []
        self.recorded_playbooks: list[dict] = []
        self.recorded_macros: list[dict] = []
        self.macro: dict | None = None
        self.macro_outcome: tuple[bool, list, str] = (True, [], "macro done")
        self.playbook: tuple[str, dict | None] = ("", None)
        self.stored_creds: dict[str, str] = {}
        self.goal_creds: dict[str, str] = {}
        self.login_history: list[dict] = [{"action": "click", "result": "ok"}]

        monkeypatch.setattr(runner_mod, "SessionMemory", lambda: self.memory)
        monkeypatch.setattr(runner_mod, "build_loki_graph", lambda: self.graph)
        monkeypatch.setattr(runner_mod, "get_native_macro", lambda goal: self.macro)
        monkeypatch.setattr(runner_mod, "replay_native_macro", self._replay_macro)
        monkeypatch.setattr(runner_mod, "get_playbook_for_goal", lambda goal: self.playbook)
        monkeypatch.setattr(runner_mod, "extract_credentials_from_goal", lambda goal: self.goal_creds)
        monkeypatch.setattr(runner_mod, "replay_login", self._replay_login)
        monkeypatch.setattr(runner_mod, "record_playbook", lambda **kw: self.recorded_playbooks.append(kw))
        monkeypatch.setattr(runner_mod, "record_native_macro", lambda **kw: self.recorded_macros.append(kw))

        harness = self

        class _Apps:
            def get_installed_apps(self):
                return ["Notes.app", "Safari.app"]

        class _Sites:
            def resolve_credentials_for_domain(self, domain):
                return dict(harness.stored_creds)

        monkeypatch.setattr(runner_mod, "AppKnowledge", _Apps)
        monkeypatch.setattr(runner_mod, "SiteKnowledge", _Sites)

    def _replay_macro(self, macro, on_step=None):
        self.macro_replays.append(macro)
        return self.macro_outcome

    def _replay_login(self, playbook, creds, on_step=None):
        self.login_replays.append((playbook, dict(creds)))
        return self.login_history

    def run(self, goal: str = "open the portal") -> dict:
        return runner_mod.run_graph(goal)


def test_macro_replay_short_circuits_before_the_graph_is_built(monkeypatch):
    h = _Harness(monkeypatch)
    h.macro = {"steps": [1]}
    assert h.run("do the thing") == {"status": "ok", "message": "macro done", "turns": 0}
    assert h.memory.commands == ["do the thing"]
    assert h.graph.invocations == []


def test_failed_macro_replay_falls_through_to_the_graph(monkeypatch):
    h = _Harness(monkeypatch)
    h.macro = {"steps": [1]}
    h.macro_outcome = (False, [], "")
    assert h.run() == {"status": "ok", "message": "done", "turns": 3}
    assert len(h.macro_replays) == 1 and len(h.graph.invocations) == 1


def test_compound_instant_like_goal_reaches_the_graph(monkeypatch):
    h = _Harness(monkeypatch)
    goal = "Open Calculator and add 2 plus 2"
    assert h.run(goal)["turns"] == 3
    assert h.graph.invocations[0][0]["goal"] == goal


@pytest.mark.parametrize("goal", [
    "Can you click the first? Search suggestion the managed tabs in chrome",
    "Click the first result in Chrome",
    "Select the second search suggestion",
    "Click the third search result in Chrome",
])
def test_ordinal_search_selection_does_not_run_a_macro_or_planner(monkeypatch, goal):
    h = _Harness(monkeypatch)
    h.macro = {"steps": [1]}

    result = h.run(goal)

    assert result["status"] == "error"
    assert "I didn't click anything or open a tab." in result["message"]
    assert h.macro_replays == []
    assert h.graph.invocations == []


@pytest.mark.parametrize(("goal", "expected"), [
    ("Click the first result", 1),
    ("Click the second result", 2),
    ("Could you click the third search result in Safari?", 3),
    ("Open the 2nd result", 2),
    ("Click the 3rd result", 3),
])
def test_numbered_result_routes_to_safari_not_macro_or_planner(monkeypatch, goal, expected):
    h = _Harness(monkeypatch)
    h.macro = {"steps": [1]}
    monkeypatch.setattr(runner_mod, "strict_offline", lambda: False)
    seen = []

    def select(position, *, authorize, cancelled):
        assert not cancelled()
        assert authorize("Manage tabs in Chrome") is None
        seen.append(position)
        return f"Opened result {position}."

    monkeypatch.setattr(runner_mod, "select_safari_result", select)

    assert h.run(goal) == {"status": "ok", "message": f"Opened result {expected}.", "turns": 0}
    assert seen == [expected]
    assert not h.macro_replays and not h.graph.invocations


def test_numbered_result_is_blocked_in_strict_offline(monkeypatch):
    h = _Harness(monkeypatch)
    monkeypatch.setattr(runner_mod, "strict_offline", lambda: True)
    monkeypatch.setattr(runner_mod, "select_safari_result", lambda *_, **kw: pytest.fail("Must not access Safari"))
    assert h.run("Click the third result in Safari")["status"] == "error"
    assert not h.graph.invocations


@pytest.mark.parametrize("goal", [
    "Search the web for Chrome managed tabs",
    "Click the link titled Managed tabs in Chrome",
    "Click the first link titled Search Results in Chrome",
])
def test_search_and_named_browser_click_still_reach_existing_route(monkeypatch, goal):
    h = _Harness(monkeypatch)
    assert h.run(goal)["status"] == "ok"
    assert h.graph.invocations[0][0]["goal"] == goal


def test_graph_gets_the_initial_state_and_recursion_limit(monkeypatch):
    h = _Harness(monkeypatch)
    h.run("open the portal")
    (state, config), = h.graph.invocations
    assert config == {"recursion_limit": 150}
    assert state["goal"] == "open the portal"
    assert state["installed_apps"] == ["Notes.app", "Safari.app"]
    assert state["session_context"] == "SESSION-CONTEXT"
    assert (state["turn"], state["plan"], state["history"], state["done"]) == (0, [], [], False)
    assert (state["current_url"], state["browser_launched"], state["step_routed"]) == ("", False, False)


def test_playbook_login_replays_with_stored_credentials(monkeypatch):
    h = _Harness(monkeypatch)
    h.playbook = (DOMAIN, LOGIN_PLAYBOOK)
    h.stored_creds = {"username": "sam", "password": "pw"}
    h.run()
    assert h.login_replays == [(LOGIN_PLAYBOOK, {"username": "sam", "password": "pw"})]
    assert h.memory.logged_in[DOMAIN] == "confirmed"
    assert h.graph.invocations[0][0]["history"] == h.login_history


def test_playbook_login_falls_back_to_credentials_in_the_goal(monkeypatch):
    h = _Harness(monkeypatch)
    h.playbook = (DOMAIN, LOGIN_PLAYBOOK)
    h.goal_creds = {"username": "kim", "password": "secret"}
    h.run()
    assert h.login_replays[0][1] == {"username": "kim", "password": "secret"}


def test_login_replay_that_reports_an_error_is_not_marked_confirmed(monkeypatch):
    h = _Harness(monkeypatch)
    h.playbook = (DOMAIN, LOGIN_PLAYBOOK)
    h.stored_creds = {"username": "sam", "password": "pw"}
    h.login_history = [{"action": "click", "result": "Error: no element"}]
    h.run()
    assert DOMAIN not in h.memory.logged_in


def test_no_credentials_leaves_login_to_the_planner(monkeypatch):
    h = _Harness(monkeypatch)
    h.playbook = (DOMAIN, LOGIN_PLAYBOOK)
    h.run()
    assert h.login_replays == []
    assert h.graph.invocations[0][0]["history"] == []


def test_already_logged_in_skips_the_login_replay(monkeypatch):
    h = _Harness(monkeypatch, memory=_Memory({DOMAIN: "confirmed"}))
    h.playbook = (DOMAIN, LOGIN_PLAYBOOK)
    h.stored_creds = {"username": "sam", "password": "pw"}
    h.run()
    assert h.login_replays == []


def test_playbook_without_login_steps_is_ignored(monkeypatch):
    h = _Harness(monkeypatch)
    h.playbook = (DOMAIN, {"known_paths": {}})
    h.stored_creds = {"username": "sam", "password": "pw"}
    h.run()
    assert h.login_replays == []


def test_successful_web_run_records_a_playbook_and_session_state(monkeypatch):
    h = _Harness(
        monkeypatch,
        final={
            "result": "ok",
            "turn": 4,
            "history": [{"action": "click"}],
            "current_url": f"https://{DOMAIN}/home",
            "page_title": "Home",
        },
    )
    h.run()
    assert h.recorded_playbooks == [
        {"domain": DOMAIN, "history": [{"action": "click"}], "post_login_url": f"https://{DOMAIN}/home"}
    ]
    assert h.memory.current_url == f"https://{DOMAIN}/home"
    assert h.memory.current_page_title == "Home"
    assert h.recorded_macros == []


def test_successful_native_run_records_a_macro(monkeypatch):
    h = _Harness(
        monkeypatch,
        final={"result": "ok", "turn": 2, "history": [{"action": "open_app"}], "_opened_app_name": "Notes"},
    )
    h.run("open notes")
    assert h.recorded_macros == [{"goal": "open notes", "app_name": "Notes", "history": [{"action": "open_app"}]}]
    assert h.recorded_playbooks == []


@pytest.mark.parametrize(
    "final",
    [
        {"result": "", "turn": 1, "current_url": f"https://{DOMAIN}/"},
        {"result": "partial", "error": "boom", "turn": 1, "current_url": f"https://{DOMAIN}/"},
        {"result": "ok", "turn": 1, "_opened_app_name": ""},
    ],
)
def test_nothing_is_recorded_without_a_clean_result(monkeypatch, final):
    h = _Harness(monkeypatch, final=final)
    h.run()
    assert h.recorded_playbooks == [] and h.recorded_macros == []


def test_run_graph_records_a_telemetry_trace(monkeypatch):
    from src.graph import telemetry

    h = _Harness(monkeypatch)
    h.run("traced goal")
    assert telemetry.last_run().goal == "traced goal"


def test_initial_state_seeds_fresh_context_and_ignores_stale_memory():
    import time
    from src.graph import runner
    from src.memory import CONTEXT_TTL_SECONDS, SessionMemory

    state = runner._initial_state(
        "What is this page about?",
        None,
        None,
        None,
        [],
        [],
        "",
        fresh_context={
            "current_app": "Safari",
            "current_url": "https://en.wikipedia.org/wiki/Doctor_Strange",
            "current_page_title": "Doctor Strange",
        },
    )
    assert state["_opened_app_name"] == "Safari"
    assert state["current_url"] == "https://en.wikipedia.org/wiki/Doctor_Strange"
    assert state["page_title"] == "Doctor Strange"

    mem = SessionMemory()
    mem.reset_context()
    mem.record_action("safari", "open_safari_result", "1", "Opened result 1: Doctor Strange.")
    assert mem.get_fresh_context().get("current_app") == "Safari"
    assert mem.get_fresh_context(now=time.time() + CONTEXT_TTL_SECONDS + 10) == {}
    mem.reset_context()


@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("What is this page about?", True),
        ("Summarize this page", True),
        ("Summarize it", True),
        ("What is available on my page?", True),
        ("Give me a summary of this article", True),
        ("Read the current Safari page", True),
        ("Explain this page please", True),
        ("Search Doctor Strange and summarize it", False),
        ("Click the first result", False),
        ("Open Notes and summarize my draft", False),
        ("Scroll down", False),
    ],
)
def test_is_active_page_summary_goal(goal, expected):
    from src.graph.goal_patterns import is_active_page_summary_goal

    assert is_active_page_summary_goal(goal) is expected


def test_active_page_summary_fast_path_and_empty_fallback(monkeypatch):
    h = _Harness(monkeypatch)
    monkeypatch.setattr(
        runner_mod,
        "read_safari_front_document",
        lambda: ("Doctor Strange (2016 film)", "Doctor Strange is a 2016 American superhero film."),
    )
    monkeypatch.setattr(
        runner_mod,
        "call_llm",
        lambda system, prompt, **kw: "It is a Wikipedia article about the 2016 Doctor Strange film.",
    )
    out = h.run("What is this page about?")
    assert out["status"] == "ok"
    assert out["turns"] == 0
    assert "Doctor Strange" in out["message"]
    assert h.graph.invocations == []

    # Empty Safari document falls through cleanly to the normal graph.
    monkeypatch.setattr(runner_mod, "read_safari_front_document", lambda: ("", ""))
    out_empty = h.run("Summarize this page")
    assert len(h.graph.invocations) == 1
    assert out_empty["status"] == "ok"
