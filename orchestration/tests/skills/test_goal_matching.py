from __future__ import annotations

import logging

import pytest

import src.graph.nodes.route as route_mod
from src.skills import all_skills, ensure_builtin_skills_loaded
from src.skills.base import Skill
from src.skills.registry import iter_goal_matches

# (goal, first match over all skills, first match among the skills the route node would consider)
# Recorded from the hard-coded calendar, mail and Spotify chains before they moved into the registry.
GOLDEN = [
    ("Schedule a meeting called Project Sync tomorrow at 3pm", ["calendar", "create_event", {"end_datetime": "<dt>", "start_datetime": "<dt>", "title": "Project Sync"}], None),
    ("Create an event in Calendar tomorrow from 9am to 10am called Standup", ["calendar", "create_event", {"end_datetime": "<dt>", "start_datetime": "<dt>", "title": "Standup"}], ["calendar", "create_event", {"end_datetime": "<dt>", "start_datetime": "<dt>", "title": "Standup"}]),
    ("Check my Calendar for a free 30 minute slot tomorrow", ["calendar", "find_free_slot", {"date": "tomorrow", "duration_minutes": "30"}], ["calendar", "find_free_slot", {"date": "tomorrow", "duration_minutes": "30"}]),
    ("What's on my calendar today?", ["calendar", "list_events_today", {}], ["calendar", "list_events_today", {}]),
    ("Add an event called Dentist on Friday at 2pm", ["calendar", "create_event", {"end_datetime": "<dt>", "start_datetime": "<dt>", "title": "Dentist"}], None),
    ("Draft an email to sam@example.com with the subject Friday and the body See you at 3pm", None, None),
    ("How many unread emails do I have?", ["mail", "list_unread", {}], ["mail", "list_unread", {}]),
    ("Send an email to bob@example.com saying hello", None, None),
    ("Check my inbox", ["mail", "read_recent_emails", {"count": "5", "summarize": "false"}], ["mail", "read_recent_emails", {"count": "5", "summarize": "false"}]),
    ("Play Blinding Lights on Spotify", ["spotify", "search", {"query": "Blinding Lights"}], ["spotify", "search", {"query": "Blinding Lights"}]),
    ("What song is playing on Spotify?", None, None),
    ("pause spotify", ["spotify", "pause", {}], ["spotify", "pause", {}]),
    ("next track on spotify", ["spotify", "next_track", {}], ["spotify", "next_track", {}]),
    ("play on Spotify", None, None),
    ("play with Spotify", None, None),
    ("open Spotify", None, None),
    ("play starlight by musonsportify", None, None),
    ("Play Neutron Star Collision by Muse on Spotify", ["spotify", "search", {"query": "Neutron Star Collision by Muse"}], ["spotify", "search", {"query": "Neutron Star Collision by Muse"}]),
    ("Search up cats on Safari", None, None),
    ("Create a note in Notes called Groceries with milk and eggs", None, None),
    ("Remind me in Reminders to call mom tomorrow at 9am", None, None),
    ("What apps do I have installed?", None, None),
    ("Schedule a meeting and email sam@example.com the invite", None, None),
    ("Play music on Spotify and schedule a meeting tomorrow at 3pm called Focus", ["calendar", "create_event", {"end_datetime": "<dt>", "start_datetime": "<dt>", "title": "Focus"}], None),
    ("Send an email to a@b.com and play Muse on Spotify", None, None),
    ("Open Calculator", None, None),
    ("Tell me a joke", None, None),
    ("", None, None),
]


@pytest.fixture(scope="module", autouse=True)
def _skills_loaded():
    ensure_builtin_skills_loaded()


def _as_list(match):
    if match is None:
        return None
    skill, intent, params = match
    # "tomorrow" resolves to a real date, which date parsing tests cover separately.
    stable = {k: ("<dt>" if k.endswith("_datetime") else v) for k, v in params.items()}
    return [skill.name, intent, stable]


@pytest.mark.parametrize("goal,expected_any,_", GOLDEN)
def test_first_match_over_all_skills(goal, expected_any, _):
    assert _as_list(next(iter_goal_matches(goal), None)) == expected_any


@pytest.mark.parametrize("goal,_,expected_route", GOLDEN)
def test_first_match_among_route_candidates(goal, _, expected_route):
    candidates = route_mod._candidate_skills(goal)
    assert _as_list(next(iter_goal_matches(goal, only=candidates), None)) == expected_route


def test_matchers_run_in_calendar_mail_spotify_order():
    ordered = [s.name for s in sorted((s for s in all_skills() if s.matcher), key=lambda s: s.match_order)]
    assert ordered == ["calendar", "mail", "spotify", "system_control"]


def test_a_failing_matcher_is_skipped_with_a_warning(caplog):
    def boom(goal):
        raise RuntimeError("bad regex")

    def hit(goal):
        return ("do_it", {"x": "1"})

    broken = Skill(name="broken", description="", app_names={"broken"}, matcher=boom, match_order=1)
    working = Skill(name="working", description="", app_names={"working"}, matcher=hit, match_order=2)
    with caplog.at_level(logging.WARNING):
        matches = list(iter_goal_matches("anything", only=[working, broken]))
    assert [(s.name, i, p) for s, i, p in matches] == [("working", "do_it", {"x": "1"})]
    assert "broken" in caplog.text


def test_skills_without_a_matcher_are_ignored():
    plain = Skill(name="plain", description="", app_names={"plain"})
    assert list(iter_goal_matches("anything", only=[plain])) == []
