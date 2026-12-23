from __future__ import annotations

import logging
from typing import Any

from src.graph.config import LokiState
from src.graph.grammars import grammar_for_skill_candidates
from src.graph.llm import call_llm, extract_json
from src.graph.prompts import STEP_ROUTE_SYSTEM
from src.runtime_policy import OfflinePolicyError
from src.skills import all_skills, discover_skill_for_app, ensure_builtin_skills_loaded, iter_goal_matches

LOGGER = logging.getLogger(__name__)

_CONTEXT_FINDINGS = 3
_FINDING_SOURCE_CHARS = 80
_CONTEXT_CHARS = 400
_ROUTE_NUM_PREDICT = 256
_LOG_STEP_CHARS = 40
_REPORTED_RESULT_CHARS = 120
_MESSAGE_STEP_CHARS = 60


def _candidate_skills(step_text: str, installed_apps: list[str] | None = None) -> list:
    step_lower = step_text.lower()
    matched = [s for s in all_skills() if any(app in step_lower for app in s.app_names)]
    if matched:
        return matched
    for app in installed_apps or []:
        name = (app or "").strip()
        if not name:
            continue
        bare = name[:-4] if name.lower().endswith(".app") else name
        if bare and bare.lower() in step_lower:
            discovered = discover_skill_for_app(bare)
            if discovered:
                return [discovered]
    return []


def _format_step_context(state: LokiState) -> str:
    parts: list[str] = []
    for f in (state.get("findings") or [])[-_CONTEXT_FINDINGS:]:
        kind = f.get("type", "finding")
        src = str(f.get("query_or_url", ""))[:_FINDING_SOURCE_CHARS]
        content = str(f.get("content", ""))[:_CONTEXT_CHARS]
        if content:
            parts.append(f"[{kind}] {src}: {content}")
    history = state.get("history") or []
    if history:
        last = history[-1]
        last_res = str(last.get("result", "")).strip()
        if last_res and "Error" not in last_res:
            parts.append(f"[previous_step_result] {last.get('action', '')}: {last_res[:_CONTEXT_CHARS]}")
    return "\n".join(parts)


def route_node(state: LokiState) -> dict[str, Any]:
    ensure_builtin_skills_loaded()

    plan = state.get("plan", [])
    plan_step = state.get("plan_step", 0)
    if not plan or plan_step >= len(plan):
        return {"step_routed": False}

    if state.get("_route_attempted_step") == plan_step:
        return {"step_routed": False}

    step_text = str(plan[plan_step])

    candidates = _candidate_skills(step_text, state.get("installed_apps"))
    if not candidates:
        return {"step_routed": False}

    det_match = next(iter_goal_matches(step_text, only=candidates), None)
    if det_match is not None:
        skill, intent_name, params = det_match
        skill_name = skill.name
    else:
        skills_context = "\n\n".join(s.describe() for s in candidates)
        ctx_block = _format_step_context(state)
        prompt = f"STEP: {step_text}\n"
        if ctx_block:
            prompt += f"\nRECENT FINDINGS / CONTEXT:\n{ctx_block}\n"
        prompt += f"\nAVAILABLE SKILLS:\n{skills_context}"

        try:
            raw = call_llm(
                STEP_ROUTE_SYSTEM,
                prompt,
                num_predict=_ROUTE_NUM_PREDICT,
                temperature=0.0,
                grammar=grammar_for_skill_candidates(candidates),
            )
            decision = extract_json(raw)
        except Exception as exc:
            LOGGER.warning("route_node: routing call failed: %s", exc)
            return {"step_routed": False}

        skill_name = decision.get("skill", "none")
        intent_name = decision.get("intent", "none")
        params = decision.get("params", {}) or {}

        if skill_name in ("none", "", None) or intent_name in ("none", "", None):
            return {"step_routed": False, "_route_attempted_step": plan_step}

        skill = next((s for s in candidates if s.name == skill_name), None)
        if skill is None:
            LOGGER.warning("route_node: unknown skill '%s'", skill_name)
            return {"step_routed": False, "_route_attempted_step": plan_step}

        # General guard: never dispatch non-search UI/app/navigation steps to web_search.search_web.
        if skill_name == "web_search" and intent_name == "search_web":
            step_l = step_text.strip().lower()
            query_l = str(params.get("query") or "").strip().lower()
            app_names = {a.lower() for s in candidates for a in s.app_names}
            has_explicit_search = any(
                k in step_l for k in ("search", "google", "look up", "find online", "browse for")
            )
            ui_verb_prefix = ("open ", "launch ", "switch to ", "go to ", "read ", "click ", "select ", "scroll ", "navigate ", "press ", "type ")
            is_non_search_step = step_l.startswith(ui_verb_prefix) and not has_explicit_search
            is_bogus_query = (
                not query_l
                or query_l in app_names
                or query_l.startswith(ui_verb_prefix)
            )
            if is_non_search_step or is_bogus_query:
                LOGGER.info("route_node: blocked non-search web_search for step '%s' (query=%r)", step_text[:_LOG_STEP_CHARS], query_l)
                return {"step_routed": False, "_route_attempted_step": plan_step}

    try:
        result_msg = skill.execute(intent_name, params)
        LOGGER.info(
            "route_node: step '%s' dispatched to %s.%s → %s",
            step_text[:_LOG_STEP_CHARS], skill_name, intent_name, result_msg,
        )
    except OfflinePolicyError as exc:
        return {"done": True, "result": str(exc), "error": str(exc)}
    except Exception as exc:
        LOGGER.warning(
            "route_node: execution failed (%s.%s): %s", skill_name, intent_name, exc
        )
        return {"step_routed": False, "_route_attempted_step": plan_step}

    on_step = state.get("on_step")
    if on_step:
        try:
            on_step(intent_name, skill_name, result_msg[:_REPORTED_RESULT_CHARS])
        except Exception:
            pass

    on_message = state.get("on_message")
    if on_message:
        try:
            on_message("step", f"{step_text[:_MESSAGE_STEP_CHARS]} (via {skill_name})")
        except Exception:
            pass

    history = list(state.get("history", []))
    history.append({"action": intent_name, "target": skill_name, "result": result_msg})

    new_step = plan_step + 1
    updates: dict[str, Any] = {
        "step_routed": True,
        "plan_step": new_step,
        "history": history,
    }
    if new_step >= len(plan):
        updates["done"] = True
        updates["result"] = result_msg
    return updates
