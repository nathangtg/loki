from __future__ import annotations

import json
from pathlib import Path

import pytest

import src.graph.nodes.reason as reason_mod

GOLDEN = Path(__file__).parent / "golden" / "assemble_prompt.json"

APPS = "INSTALLED APPS:\n  - Notes\n  - Safari"
LONG_TEXT = "Revenue grew 14% in Q3. " * 80
ELEMENTS = '[00] button "New"\n[01] textfield "Search"'

NATIVE = {"goal": "Open Notes and write a summary", "current_url": ""}
WEB = {"goal": "Check my timetable", "current_url": "https://portal.example.com/home", "page_title": "Home"}

# name -> (state, current_step, is_native, history_block, elements, failed_targets, extras)
CASES = {
    "native_minimal": (NATIVE, "", True, "  (none)", "", set(), {}),
    "native_full": (
        {
            **NATIVE,
            "shortcuts_raw": "New Note -> Cmd+N",
            "findings": [
                {"type": "read", "query_or_url": "q3.pdf", "content": "Revenue grew 14%."},
                {"type": "search", "query_or_url": "revenue", "content": "x" * 1200},
            ],
            "user_answer": "the Q3 one",
            "page_text": LONG_TEXT,
            "ui_delta_summary": "+2 new UI element(s), -1 removed",
            "history": [{"action": "type_text", "target": "[01]", "result": "typed hello"}],
        },
        "Type the summary",
        True,
        "  1. open_app Notes -> OK",
        ELEMENTS,
        {"[00]", "[03]"},
        {},
    ),
    "native_click_step_skips_page_text": (
        {**NATIVE, "page_text": "some page text"},
        "Click the New button",
        True,
        "  (none)",
        ELEMENTS,
        set(),
        {},
    ),
    "click_step_without_elements_keeps_page_text": (
        {**NATIVE, "page_text": "some page text"},
        "Click the New button",
        True,
        "  (none)",
        "   ",
        set(),
        {},
    ),
    "navigate_click_step_keeps_page_text": (
        {**NATIVE, "page_text": "some page text"},
        "Click then navigate to settings",
        True,
        "  (none)",
        ELEMENTS,
        set(),
        {},
    ),
    "hint_after_open_app_in_single_step_plan": (
        {**NATIVE, "plan": ["Open Notes"], "history": [{"action": "open_app", "target": "Notes", "result": "Opened Notes"}]},
        "Open Notes",
        True,
        "  1. open_app Notes -> Opened Notes",
        "",
        set(),
        {},
    ),
    "no_hint_after_open_app_in_longer_plan": (
        {**NATIVE, "plan": ["Open Notes", "Write"], "history": [{"action": "open_app", "target": "Notes", "result": "Opened Notes"}]},
        "Open Notes",
        True,
        "  1. open_app Notes -> Opened Notes",
        "",
        set(),
        {},
    ),
    "no_hint_after_failed_open_app": (
        {**NATIVE, "plan": ["Open Notes"], "history": [{"action": "open_app", "target": "Notes", "result": "Error: not found"}]},
        "Open Notes",
        True,
        "  1. open_app Notes -> Error: not found",
        "",
        set(),
        {},
    ),
    "no_hint_after_type_text_that_pressed_return": (
        {**NATIVE, "history": [{"action": "type_text", "target": "[01]", "result": "typed x and pressed return"}]},
        "Search",
        True,
        "  1. type_text",
        "",
        set(),
        {},
    ),
    "native_without_app_list": (NATIVE, "Open Notes", True, "  (none)", "", set(), {"apps": "raise"}),
    "web_known_site_credentials_and_page": (
        {**WEB, "page_text": "Welcome back", "findings": []},
        "Open the timetable",
        False,
        "  (none)",
        ELEMENTS,
        set(),
        {"known_url": "https://timetable.example.com/", "creds": "Stored login for portal.example.com"},
    ),
    "web_known_site_same_host_has_no_target_line": (
        WEB,
        "Open the timetable",
        False,
        "  (none)",
        ELEMENTS,
        set(),
        {"known_url": "https://portal.example.com/other"},
    ),
    "web_without_page_title": (
        {"goal": "Check my timetable", "current_url": "https://portal.example.com/"},
        "",
        False,
        "  (none)",
        "",
        set(),
        {},
    ),
    "web_site_lookup_failure_is_ignored": (WEB, "Open the timetable", False, "  (none)", ELEMENTS, set(), {"sites": "raise"}),
    "page_text_is_compressed_when_enabled": (
        {**NATIVE, "page_text": LONG_TEXT},
        "Read the report",
        True,
        "  (none)",
        "",
        set(),
        {"compress": True},
    ),
    "whitespace_only_page_text_is_dropped": (
        {**NATIVE, "page_text": "   \n  "},
        "Read the report",
        True,
        "  (none)",
        ELEMENTS,
        set(),
        {},
    ),
}


class _Sites:
    def __init__(self, extras: dict):
        self.extras = extras

    def resolve_site_url(self, goal: str) -> str:
        if self.extras.get("sites") == "raise":
            raise RuntimeError("lookup failed")
        return self.extras.get("known_url", "")

    def get_credential_context(self, url: str, elements: str) -> str:
        return self.extras.get("creds", "")


def render(name: str, monkeypatch: pytest.MonkeyPatch) -> str:
    state, step, is_native, history_block, elements, failed, extras = CASES[name]

    def apps(self, limit=40):
        if extras.get("apps") == "raise":
            raise RuntimeError("no apps")
        return APPS

    monkeypatch.setattr(reason_mod.AppKnowledge, "format_for_prompt", apps)
    monkeypatch.setattr(reason_mod, "SiteKnowledge", lambda: _Sites(extras))
    monkeypatch.setattr(reason_mod, "PROMPT_COMPRESSION_ENABLED", bool(extras.get("compress")))
    monkeypatch.setattr(reason_mod, "compress_page_text", lambda text: "COMPRESSED:" + text[:40])
    return reason_mod._assemble_prompt(state, step, is_native, history_block, elements, failed)


@pytest.mark.parametrize("name", sorted(CASES))
def test_prompt_text_matches_recorded_output(name, monkeypatch):
    expected = json.loads(GOLDEN.read_text())
    assert render(name, monkeypatch) == expected[name]


def test_every_case_has_a_recorded_output():
    assert sorted(json.loads(GOLDEN.read_text())) == sorted(CASES)
