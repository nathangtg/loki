from __future__ import annotations

import logging
from typing import Any

from src.graph.config import LokiState
from src.graph.goal_patterns import (
    extract_direct_web_search_query,
    is_bogus_web_search_dispatch,
    is_compound_web_goal,
    is_info_question,
    is_safari_status_query,
)
from src.graph.grammars import grammar_for_skill_candidates
from src.graph.llm import call_llm, extract_json
from src.graph.prompts import SKILL_ROUTE_SYSTEM
from src.memory import SessionMemory
from src.runtime_policy import OfflinePolicyError
from src.skills import all_skills, discover_skill_for_app, ensure_builtin_skills_loaded, iter_goal_matches
from src.skills.registry import find_skill_by_name

LOGGER = logging.getLogger(__name__)

_ROUTE_NUM_PREDICT = 256

def _matched_hardcoded_skills(goal: str, plan: list[str] | None = None) -> list:
    goal_lower = (goal or "").lower()
    is_multi_step = bool(plan and len(plan) > 1) or is_compound_web_goal(goal)
    matched = [
        s
        for s in all_skills()
        if any(app in goal_lower for app in s.app_names)
        and not (is_multi_step and s.name == "web_search")
    ]
    if (
        not matched
        and not is_multi_step
        and any(k in goal_lower for k in ("search", "look up", "weather", "forecast"))
    ):
        ws = find_skill_by_name("web_search")
        if ws:
            matched.append(ws)
    if not any(s.name == "calendar" for s in matched) and any(
        k in goal_lower for k in ("schedule", "appointment", "calendar", "free slot", "create an event", "add an event", "book a ")
    ):
        cal = find_skill_by_name("calendar")
        if cal:
            matched.append(cal)
    return matched


def _mentioned_installed_app(goal: str, installed_apps: list[str]) -> str | None:
    goal_lower = (goal or "").lower()
    for app in installed_apps:
        name = (app or "").strip()
        if not name:
            continue
        bare = name[:-4] if name.lower().endswith(".app") else name
        if bare and bare.lower() in goal_lower:
            return bare
    return None


def _run_skill(
    state: LokiState,
    skill: Any,
    intent_name: str,
    params: dict[str, Any],
    target_label: str | None = None,
) -> dict[str, Any] | None:
    try:
        result_msg = skill.execute(intent_name, params)
        LOGGER.info("skill_node: executed %s.%s → %s", skill.name, intent_name, result_msg[:120])
    except OfflinePolicyError as exc:
        return {"done": True, "result": str(exc), "error": str(exc)}
    except Exception as exc:
        LOGGER.warning("skill_node: %s.%s failed: %s", skill.name, intent_name, exc)
        return None

    on_step = state.get("on_step")
    if on_step:
        try:
            on_step(intent_name, skill.name, result_msg[:120])
        except Exception:
            pass

    try:
        SessionMemory().record_action("skill", intent_name, target_label or skill.name, result_msg[:200])
    except Exception:
        pass

    history = list(state.get("history", []))
    history.append({"action": intent_name, "target": target_label or skill.name, "result": result_msg})
    return {
        "done": True,
        "result": result_msg,
        "history": history,
    }


def _execute_and_record(
    state: LokiState,
    skill_name: str,
    intent_name: str,
    params: dict[str, Any],
    target_label: str | None = None,
) -> dict[str, Any] | None:
    skill = find_skill_by_name(skill_name)
    if skill is None:
        return None
    return _run_skill(state, skill, intent_name, params, target_label)


def _try_direct_routes(state: LokiState, goal: str) -> dict[str, Any] | None:
    direct_query = extract_direct_web_search_query(goal)
    if direct_query:
        res = _execute_and_record(state, "web_search", "search_web", {"query": direct_query}, target_label=direct_query)
        if res:
            return res

    if is_safari_status_query(goal):
        res = _execute_and_record(state, "web_search", "describe_open_tabs", {}, target_label="Safari")
        if res:
            return res

    for skill, intent_name, params in iter_goal_matches(goal):
        res = _run_skill(state, skill, intent_name, params)
        if res:
            return res
    return None


def _candidate_skills_for(state: LokiState, goal: str) -> list[Any]:
    candidates = _matched_hardcoded_skills(goal, state.get("plan"))
    if candidates:
        return candidates

    mentioned_app = _mentioned_installed_app(goal, state.get("installed_apps", []))
    if mentioned_app and (is_info_question(goal) or is_compound_web_goal(goal)):
        # Generated .sdef skills only expose single-app commands; they cannot answer
        # questions or drive multi-step web goals, so let plan/UI handle them.
        LOGGER.info("skill_node: skipping discovered %s skill for question/compound goal", mentioned_app)
    elif mentioned_app:
        discovered = discover_skill_for_app(mentioned_app)
        if discovered:
            return [discovered]
    return []


def _choose_skill_with_llm(goal: str, candidates: list[Any]) -> tuple[Any, str, dict[str, Any]] | None:
    skills_context = "\n\n".join(s.describe() for s in candidates)
    prompt = f"GOAL: {goal}\n\nAVAILABLE SKILLS:\n{skills_context}"

    try:
        raw = call_llm(
            SKILL_ROUTE_SYSTEM,
            prompt,
            num_predict=_ROUTE_NUM_PREDICT,
            temperature=0.0,
            grammar=grammar_for_skill_candidates(candidates),
        )
        decision = extract_json(raw)
    except Exception as exc:
        LOGGER.warning("skill_node: routing call failed: %s", exc)
        return None

    skill_name = decision.get("skill", "none")
    intent_name = decision.get("intent", "none")
    params = decision.get("params", {}) or {}

    if skill_name in ("none", "", None) or intent_name in ("none", "", None):
        return None

    skill = next((s for s in candidates if s.name == skill_name), None)
    if skill is None:
        LOGGER.warning("skill_node: unknown skill '%s'", skill_name)
        return None
    if (
        skill_name == "web_search"
        and intent_name == "search_web"
        and is_bogus_web_search_dispatch(goal, str(params.get("query") or ""), candidates)
    ):
        LOGGER.info("skill_node: blocked non-search web_search for goal '%s' (query=%r)", goal[:60], str(params.get("query") or ""))
        return None
    return skill, intent_name, params


def skill_node(state: LokiState) -> dict[str, Any]:
    ensure_builtin_skills_loaded()
    goal = state.get("goal", "")

    direct = _try_direct_routes(state, goal)
    if direct:
        return direct

    candidates = _candidate_skills_for(state, goal)
    if not candidates:
        return {}

    choice = _choose_skill_with_llm(goal, candidates)
    if choice is None:
        return {}
    skill, intent_name, params = choice
    return _run_skill(state, skill, intent_name, params) or {}
