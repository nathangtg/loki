from __future__ import annotations

import pytest

from src.graph.grammars import (
    ACTION_GRAMMAR,
    AUTOMATION_STEPS_GRAMMAR,
    PLAN_GRAMMAR,
    REFLECT_GRAMMAR,
    grammar_cache_stats,
    grammar_for_skill_candidates,
    grammar_for_step,
    load_grammar,
)
from src.graph.nodes.skill import _candidate_skills_for
from src.graph.prompt_utils import narrow_elements_iterative, rank_elements
from src.skills import all_skills, ensure_builtin_skills_loaded, iter_goal_matches


_GOLDEN_DIRECT_MATCHES = [
    ("How many unread emails do I have?", "mail", "list_unread"),
]

_GOLDEN_SKILL_CANDIDATES = [
    ("What's on my calendar today?", "calendar"),
    ("Check my Calendar for a free 30 minute slot tomorrow", "calendar"),
    ("Remind me in Reminders to call mom tomorrow at 9am", "reminders"),
    ("Create a note in Notes called Groceries with milk and eggs", "notes"),
    ("Search Spotlight for budget", "finder"),
    ("What is Sam's email in Contacts?", "contacts"),
    ("What song is playing on Spotify?", "spotify"),
    ("Set my Mac's volume to 20 percent", "system_control"),
    ("Run the shortcut named Good Morning", "shortcuts"),
]


def test_golden_builtin_skills_loaded_and_match():
    ensure_builtin_skills_loaded()
    skills = all_skills()
    assert len(skills) >= 15

    for goal, expected_skill, expected_intent in _GOLDEN_DIRECT_MATCHES:
        match = next(iter_goal_matches(goal), None)
        assert match is not None, f"Expected deterministic skill match for: {goal!r}"
        skill, intent_name, _params = match
        assert skill.name == expected_skill, f"{goal!r} matched {skill.name}, expected {expected_skill}"
        assert intent_name == expected_intent, f"{goal!r} matched {intent_name}, expected {expected_intent}"

    for goal, expected_skill in _GOLDEN_SKILL_CANDIDATES:
        candidates = _candidate_skills_for({"goal": goal, "plan": [goal], "installed_apps": []}, goal)
        names = [c.name for c in candidates]
        assert expected_skill in names, f"{goal!r} candidates {names} missing {expected_skill}"


def test_golden_element_grounding_lexical_fast_gate():
    elements = [f"[{i:02d}] <button> Section {i}" for i in range(60)]
    elements[42] = "[42] <a @FinancePanel> Open Fees Summary"
    top = rank_elements(elements, "Click Open Fees Summary", "Check Fees Summary", top_k=10, use_fast_gate=True)
    assert any("[42]" in line for line in top)

    top_iter = narrow_elements_iterative(
        elements, "Click Open Fees Summary", "Check Fees Summary", top_k=10, use_fast_gate=True
    )
    assert any("[42]" in line for line in top_iter)


def test_golden_grammars_compile_and_report_cache_stats():
    pytest.importorskip("llama_cpp")
    ensure_builtin_skills_loaded()
    skills = all_skills()

    for g in (ACTION_GRAMMAR, PLAN_GRAMMAR, AUTOMATION_STEPS_GRAMMAR, REFLECT_GRAMMAR):
        assert load_grammar(g) is not None

    assert grammar_for_skill_candidates(skills[:5]) is not None
    assert grammar_for_step("Open Calculator", installed_apps=["Calculator.app"]) is not None
    assert grammar_for_step("Click Submit", valid_indices=("[0]", "[1]")) is not None

    stats = grammar_cache_stats()
    assert set(stats) == {"hits", "misses", "currsize", "maxsize"}
    assert stats["currsize"] > 0
