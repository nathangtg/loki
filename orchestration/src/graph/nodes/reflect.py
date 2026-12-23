from __future__ import annotations

import logging
import re
from typing import Any

from src.graph.answers import goal_needs_spoken_answer, synthesize_answer_or_complete
from src.graph.config import HistoryEntry, LokiState
from src.graph.grammars import REFLECT_GRAMMAR, load_grammar
from src.graph.llm import call_llm, extract_json
from src.graph.prompts import REFLECT_SYSTEM
from src.audio.tts.system import humanize_goal_completion

LOGGER = logging.getLogger(__name__)

_FAILURE_WORDS = ("error", "no element", "could not", "failed", "unknown application", "timed out")
_FAST_CONTINUE_ACTIONS = frozenset({"wait", "read_page", "scroll", "key_combo"})
_ADVANCING_ACTIONS = frozenset({"open_app", "navigate", "click", "type_content", "web_search", "read_url", "write_content"})
_RECOVERY_FAILURES = 2
_RECENT_WINDOW = 4
_RECENT_RESULT_CHARS = 100
_LAST_RESULT_CHARS = 200
_REFLECT_NUM_PREDICT = 256


def _is_failed_result(res_text: str) -> bool:
    low = (res_text or "").lower()
    return any(w in low for w in _FAILURE_WORDS)


def _apply_plan_adjustment(
    plan: list[str],
    plan_step: int,
    decision: dict[str, Any],
) -> tuple[list[str], int, bool]:
    adjust = str(decision.get("adjust") or "none").strip().lower()
    raw_new = decision.get("new_steps") or []
    new_steps = [str(s).strip() for s in raw_new if str(s).strip()]
    updated_plan = list(plan)
    updated_step = plan_step
    goal_complete = bool(decision.get("goal_complete", False))

    if adjust == "insert" and new_steps:
        updated_plan[plan_step + 1 : plan_step + 1] = new_steps
        updated_step = min(plan_step + 1, len(updated_plan) - 1)
    elif adjust == "replace" and new_steps:
        updated_plan = updated_plan[:plan_step] + new_steps
        updated_step = plan_step
    elif adjust == "skip":
        if plan_step + 1 < len(updated_plan):
            updated_step = plan_step + 1
        else:
            goal_complete = True
    elif decision.get("step_complete") and plan_step + 1 < len(updated_plan):
        updated_step = plan_step + 1

    return updated_plan, updated_step, goal_complete

_BEYOND_OPEN_GOAL_RE = re.compile(
    r"\b(search|look\s+up|google|navigate|go\s+to|browse|type|write|compose|click|tap|"
    r"play|send|reply|find|download|upload|install|and\s+then|then)\b",
    re.IGNORECASE,
)


def _goal_is_only_open_app(goal: str) -> bool:
    return not _BEYOND_OPEN_GOAL_RE.search(goal or "")


def _finishes_single_open_app(state: LokiState, plan: list[str], last_action: str, last_result_lower: str) -> bool:
    return (
        len(plan) == 1
        and last_action == "open_app"
        and "error" not in last_result_lower
        and _goal_is_only_open_app(state.get("goal", ""))
    )


def _consecutive_failures(history: list[HistoryEntry]) -> int:
    count = 0
    for h in reversed(history[-_RECENT_WINDOW:]):
        if not _is_failed_result(str(h.get("result", ""))):
            break
        count += 1
    return count


def _action_signature(entry: HistoryEntry) -> tuple[str, str]:
    action = str(entry.get("action") or "").strip().lower()
    target = str(entry.get("selector") or entry.get("target") or "").strip().lower()[:60]
    return action, target


def _detect_cycle(history: list[HistoryEntry], ui_delta_summary: str = "") -> str | None:
    """Detects repeating action cycles or no-op click stagnation."""
    entries = [h for h in history if str(h.get("action") or "").lower() != "summary"]
    if len(entries) >= 4:
        s4, s3, s2, s1 = (_action_signature(e) for e in entries[-4:])
        if s1 == s3 and s2 == s4 and s1 != s2:
            return f"alternating cycle {s2[0]}({s2[1]}) <-> {s1[0]}({s1[1]})"
    if len(entries) >= 3:
        s3, s2, s1 = (_action_signature(e) for e in entries[-3:])
        if s1 == s2 == s3 and s1[0] != "scroll":
            return f"repeated action {s1[0]}({s1[1]}) x3"
    if len(entries) >= 2 and (ui_delta_summary or "").startswith("0 structural"):
        s2, s1 = (_action_signature(e) for e in entries[-2:])
        if s1[0] == "click" and s1 == s2:
            return f"no-op click on {s1[1] or 'element'}"
    return None


def _recovery_prompt(
    state: LokiState,
    plan: list[str],
    plan_step: int,
    history: list[HistoryEntry],
    *,
    heading: str = "RECENT FAILED ACTIONS",
) -> str:
    cur_step_text = plan[plan_step] if plan_step < len(plan) else ""
    recent_lines = "\n".join(
        f"- {h.get('action')}: {h.get('target', '')} -> {str(h.get('result', ''))[:_RECENT_RESULT_CHARS]}"
        for h in history[-_RECENT_WINDOW:]
    )
    return (
        f"GOAL: {state.get('goal', '')}\n"
        f"CURRENT PLAN: {plan}\n"
        f"CURRENT STEP ({plan_step + 1}/{len(plan)}): {cur_step_text}\n"
        f"{heading}:\n{recent_lines}"
    )


def _recover_with_llm(
    state: LokiState,
    plan: list[str],
    plan_step: int,
    history: list[HistoryEntry],
    *,
    heading: str = "RECENT FAILED ACTIONS",
) -> dict[str, Any] | None:
    try:
        raw = call_llm(
            REFLECT_SYSTEM,
            _recovery_prompt(state, plan, plan_step, history, heading=heading),
            num_predict=_REFLECT_NUM_PREDICT,
            temperature=0.0,
            grammar=load_grammar(REFLECT_GRAMMAR),
        )
        decision = extract_json(raw)
        if not decision:
            return None
        new_plan, new_step, is_done = _apply_plan_adjustment(plan, plan_step, decision)
        LOGGER.info(
            "reflect: LLM plan adjustment '%s' -> step %d/%d",
            decision.get("adjust", "none"),
            new_step + 1,
            len(new_plan),
        )
        updates: dict[str, Any] = {"plan": new_plan, "plan_step": new_step}
        if is_done:
            updates["done"] = True
            updates["result"] = synthesize_answer_or_complete(state, history)
        return updates
    except Exception as exc:
        LOGGER.debug("reflect: LLM recovery reflection skipped: %s", exc)
        return None


def _after_failure(
    state: LokiState, plan: list[str], plan_step: int, history: list[HistoryEntry], last_action: str
) -> dict[str, Any]:
    if _consecutive_failures(history) >= _RECOVERY_FAILURES and plan:
        recovered = _recover_with_llm(state, plan, plan_step, history)
        if recovered is not None:
            return recovered

    LOGGER.info(
        "reflect: last action '%s' reported failure — retrying step %d without LLM call",
        last_action,
        plan_step + 1,
    )
    return {}


def _sync_step_statuses(
    state: LokiState,
    plan: list[str],
    new_step: int,
    *,
    mark_index: int | None = None,
    mark_status: str = "done",
    finish_all: bool = False,
) -> list[str]:
    prev = list(state.get("step_statuses") or [])
    if len(prev) != len(plan):
        statuses = ["done" if i < new_step else ("active" if i == new_step else "pending") for i in range(len(plan))]
    else:
        statuses = prev
    if mark_index is not None and 0 <= mark_index < len(statuses):
        statuses[mark_index] = mark_status
    if finish_all:
        for i in range(len(statuses)):
            if statuses[i] in ("pending", "active"):
                statuses[i] = "done" if i <= new_step else "skipped"
    else:
        for i in range(len(statuses)):
            if i == new_step and statuses[i] in ("pending", "active"):
                statuses[i] = "active"
            elif i != new_step and statuses[i] == "active":
                statuses[i] = "pending"
    return statuses


def _emit_plan_status(state: LokiState, plan: list[str], statuses: list[str], current_step: int) -> None:
    on_message = state.get("on_message")
    if not on_message or not plan:
        return
    try:
        import json

        on_message(
            "plan_status",
            json.dumps({"steps": plan, "statuses": statuses, "current_step": current_step}),
        )
    except Exception:
        pass


def _after_success(
    state: LokiState,
    plan: list[str],
    plan_step: int,
    history: list[HistoryEntry],
    last_action: str,
    last_result_lower: str,
) -> dict[str, Any]:
    advances = last_action in _ADVANCING_ACTIONS or (
        last_action == "type_text" and "pressed return" in last_result_lower
    )
    if not (advances and plan):
        return {}

    if plan_step < len(plan) - 1:
        new_step = plan_step + 1
        statuses = _sync_step_statuses(state, plan, new_step, mark_index=plan_step, mark_status="done")
        _emit_plan_status(state, plan, statuses, new_step)
        LOGGER.info("reflect: deterministic advance step %d→%d after '%s'", plan_step + 1, new_step + 1, last_action)
        return {"plan_step": new_step, "step_statuses": statuses}
    if not goal_needs_spoken_answer(state.get("goal", "")):
        statuses = _sync_step_statuses(state, plan, plan_step, mark_index=plan_step, mark_status="done", finish_all=True)
        _emit_plan_status(state, plan, statuses, plan_step)
        LOGGER.info("reflect: final step '%s' succeeded — marking goal complete", last_action)
        return {"done": True, "result": synthesize_answer_or_complete(state, history), "step_statuses": statuses}
    return {}


def reflect_node(state: LokiState) -> dict[str, Any]:
    if state.get("done"):
        return {}

    history = state.get("history", [])
    if not history:
        return {}

    plan = list(state.get("plan", []))
    plan_step = state.get("plan_step", 0)

    last = history[-1]
    last_action = last.get("action", "")
    last_result_lower = str(last.get("result", ""))[:_LAST_RESULT_CHARS].lower()

    if _finishes_single_open_app(state, plan, last_action, last_result_lower):
        LOGGER.info("reflect: single-step open_app succeeded — marking goal complete")
        return {
            "done": True,
            "result": humanize_goal_completion(state.get("goal", ""), history=history),
        }

    if _is_failed_result(last_result_lower):
        return _after_failure(state, plan, plan_step, history, last_action)

    cycle = _detect_cycle(history, str(state.get("ui_delta_summary") or ""))
    if cycle is not None:
        LOGGER.warning("reflect: detected %s — breaking loop", cycle)
        has_page_text = bool(str(state.get("page_text") or "").strip())
        if (last_action == "read_page" or has_page_text) and goal_needs_spoken_answer(state.get("goal", "")):
            return {
                "done": True,
                "result": synthesize_answer_or_complete(state, history),
            }
        if plan:
            recovered = _recover_with_llm(
                state,
                plan,
                plan_step,
                history,
                heading=f"ACTION LOOP DETECTED ({cycle})",
            )
            if recovered is not None:
                return recovered
        return {
            "done": True,
            "result": f"I stopped because I kept repeating the same step ({cycle}).",
        }

    if last_action in _FAST_CONTINUE_ACTIONS:
        LOGGER.info("reflect: fast-continue after '%s'", last_action)
        return {}

    return _after_success(state, plan, plan_step, history, last_action, last_result_lower)
