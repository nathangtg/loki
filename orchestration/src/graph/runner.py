from __future__ import annotations

import logging
from typing import Any, Callable

from src.graph import telemetry
from src.graph.builder import build_loki_graph
from src.graph.config import LokiState
from src.graph.goal_patterns import is_active_page_summary_goal, match_search_selection
from src.graph.llm import call_llm
from src.graph.instant import match_instant_command
from src.graph.nodes.act import act_node, check_safety_gate
from src.graph.replay import extract_credentials_from_goal, replay_login, replay_native_macro
from src.knowledge.app_knowledge import AppKnowledge
from src.knowledge.playbook import (
    extract_domain,
    get_native_macro,
    get_playbook_for_goal,
    record_native_macro,
    record_playbook,
)
from src.knowledge.site_knowledge import SiteKnowledge
from src.memory import SessionMemory
from src.runtime_policy import OFFLINE_BLOCKED, strict_offline
from src.tools.utils.safari_results import SafariResultError, select_safari_result
from src.tools.utils.safari import read_safari_front_document

LOGGER = logging.getLogger(__name__)

RECURSION_LIMIT = 150


def run_graph(
    goal: str,
    on_step: Callable[..., Any] | None = None,
    on_message: Callable[..., Any] | None = None,
    ask_user: Callable[..., Any] | None = None,
    ask_approval: Callable[..., Any] | None = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    with telemetry.run(goal):
        return _run(goal, on_step, on_message, ask_user, cancel_event, ask_approval=ask_approval)


def _run(
    goal: str,
    on_step: Callable[..., Any] | None,
    on_message: Callable[..., Any] | None,
    ask_user: Callable[..., Any] | None,
    cancel_event: Any = None,
    *,
    ask_approval: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    memory = SessionMemory()
    memory.record_command(goal)

    if cancel_event is not None and cancel_event.is_set():
        return {"status": "cancelled", "message": "Cancelled by user.", "turns": 0}

    offline = strict_offline()
    selection = match_search_selection(goal)
    if selection is not None:
        # An unsupported search surface must not fall through to a new search.
        if not selection.page_result:
            return {
                "status": "error",
                "message": (
                    "I can't reliably identify the requested item in that search list. "
                    "I didn't click anything or open a tab. If it's a link on the page, tell me its exact title."
                ),
                "turns": 0,
            }
        if offline:
            return {"status": "error", "message": OFFLINE_BLOCKED, "turns": 0}
        return _run_safari_selection(goal, selection.position, ask_user, cancel_event, ask_approval=ask_approval)

    if not offline:
        if is_active_page_summary_goal(goal):
            summary_outcome = _run_active_page_summary(goal, memory, on_step, cancel_event)
            if summary_outcome is not None:
                return summary_outcome

        instant = match_instant_command(goal)
        if instant is not None:
            state: LokiState = {
                "next_action": instant,
                "on_step": on_step,
                "on_message": on_message,
                "ask_user": ask_user,
                "ask_approval": ask_approval,
                "cancel_event": cancel_event,
            }
            with telemetry.stage("instant_command"):
                outcome = act_node(state, instant=True)
            status = "error" if outcome.get("error") else "ok"
            if cancel_event is not None and cancel_event.is_set():
                return {"status": "cancelled", "message": "Cancelled by user.", "turns": 0}
            if hasattr(memory, "record_turn"):
                memory.record_turn(goal, status, str(outcome["result"]))
            return {"status": status, "message": outcome["result"], "turns": 0}

        macro_message = _replay_known_macro(goal, on_step)
        if macro_message is not None:
            return {"status": "ok", "message": macro_message, "turns": 0}

    graph = build_loki_graph()
    apps = _installed_apps()
    replay_history = [] if offline else _replay_login_if_known(goal, memory, on_step)

    fresh_ctx = memory.get_fresh_context() if hasattr(memory, "get_fresh_context") else {}
    final = graph.invoke(
        _initial_state(
            goal,
            on_step,
            on_message,
            ask_user,
            apps,
            replay_history,
            memory.get_state_only(),
            cancel_event=cancel_event,
            ask_approval=ask_approval,
            fresh_context=fresh_ctx,
        ),
        config={"recursion_limit": RECURSION_LIMIT},
    )
    if not offline:
        _record_outcome(goal, memory, final)

    final_status = (
        "cancelled" if (cancel_event is not None and cancel_event.is_set())
        else "error" if offline and final.get("error") else "ok"
    )
    final_message = final.get("result", "")
    if hasattr(memory, "record_turn"):
        memory.record_turn(goal, final_status, str(final_message))

    return {
        "status": final_status,
        "message": final_message,
        "turns": final.get("turn", 0),
    }


def _run_active_page_summary(
    goal: str,
    memory: Any,
    on_step: Callable[..., Any] | None,
    cancel_event: Any,
) -> dict[str, Any] | None:
    if cancel_event is not None and cancel_event.is_set():
        return {"status": "cancelled", "message": "Cancelled by user.", "turns": 0}
    with telemetry.stage("active_page_summary"):
        try:
            title, text = read_safari_front_document()
        except Exception as exc:
            LOGGER.debug("active_page_summary: Safari read skipped: %s", exc)
            return None
        clean_text = (text or "").strip()
        if not clean_text:
            return None
        if on_step:
            try:
                on_step("read_page", title or "Safari", f"Read Safari page ({len(clean_text)} chars)")
            except Exception:
                pass
        if cancel_event is not None and cancel_event.is_set():
            return {"status": "cancelled", "message": "Cancelled by user.", "turns": 0}
        prompt = (
            f"PAGE TITLE: {title or 'Untitled'}\n"
            f"PAGE TEXT:\n{clean_text[:6000]}\n\n"
            f"USER REQUEST: {goal}"
        )
        try:
            answer = call_llm(
                "You summarize or answer questions about the currently open web page concisely "
                "using only the provided page text. If the text does not contain the answer, say so honestly.",
                prompt,
                num_predict=256,
                temperature=0.0,
            ).strip()
        except Exception as exc:
            LOGGER.warning("active_page_summary: LLM call failed: %s", exc)
            return None
        if not answer:
            return None
    if hasattr(memory, "record_action"):
        memory.record_action("safari", "read_page", title or "Safari page", answer[:200])
    if hasattr(memory, "record_turn"):
        memory.record_turn(goal, "ok", answer)
    return {"status": "ok", "message": answer, "turns": 0}


def _run_safari_selection(
    goal: str,
    position: int,
    ask_user: Callable[..., Any] | None,
    cancel_event: Any,
    *,
    ask_approval: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    def cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    def authorize(title: str) -> str | None:
        return check_safety_gate(
            "click",
            {"action": "click", "target": title},
            {"ask_user": ask_user, "ask_approval": ask_approval, "cancel_event": cancel_event},
        )

    with telemetry.stage("safari_result_selection"):
        try:
            message = select_safari_result(position, authorize=authorize, cancelled=cancelled)
        except SafariResultError as exc:
            if cancelled():
                return {"status": "cancelled", "message": "Cancelled by user.", "turns": 0}
            return {"status": "error", "message": str(exc), "turns": 0}
    memory = SessionMemory()
    if hasattr(memory, "record_action"):
        memory.record_action("safari", "open_safari_result", str(position), message)
    if hasattr(memory, "record_turn"):
        memory.record_turn(goal, "ok", message)
    return {"status": "ok", "message": message, "turns": 0}


def _replay_known_macro(goal: str, on_step: Callable[..., Any] | None) -> str | None:
    native_macro = get_native_macro(goal)
    if not native_macro:
        return None
    with telemetry.stage("macro_replay"):
        replayed, _history, message = replay_native_macro(native_macro, on_step=on_step)
    if not replayed:
        return None
    LOGGER.info("Replayed native AXPath macro for goal '%s' in 0 LLM turns", goal[:60])
    return message


def _installed_apps() -> list[str]:
    try:
        return AppKnowledge().get_installed_apps()
    except Exception:
        return []


def _login_credentials(goal: str, domain: str) -> dict[str, str]:
    try:
        creds = SiteKnowledge().resolve_credentials_for_domain(domain)
    except Exception:
        creds = {}
    if not (creds.get("username") and creds.get("password")):
        extracted = extract_credentials_from_goal(goal)
        if extracted.get("username"):
            creds["username"] = extracted["username"]
        if extracted.get("password"):
            creds["password"] = extracted["password"]
    return creds


def _replay_login_if_known(
    goal: str, memory: SessionMemory, on_step: Callable[..., Any] | None
) -> list[dict[str, Any]]:
    domain, playbook = get_playbook_for_goal(goal)
    if not (playbook and playbook.get("login")):
        return []

    logged_in = memory.logged_in.get(domain) or ""
    if logged_in:
        LOGGER.info("Already on %s (logged_in=%s) — skipping playbook login", domain, logged_in)
        return []

    creds = _login_credentials(goal, domain)
    if not (creds.get("username") and creds.get("password")):
        LOGGER.info("Playbook exists for %s but no credentials in goal — delegating to planner", domain)
        return []

    LOGGER.info("Replaying playbook for %s (%d login steps)", domain, len(playbook["login"]))
    with telemetry.stage("login_replay"):
        history = replay_login(playbook, creds, on_step=on_step)
    if history and "Error" not in history[-1].get("result", ""):
        memory.logged_in[domain] = "confirmed"
    return history


def _initial_state(
    goal: str,
    on_step: Callable[..., Any] | None,
    on_message: Callable[..., Any] | None,
    ask_user: Callable[..., Any] | None,
    installed_apps: list[str],
    history: list[dict[str, Any]],
    session_context: str,
    cancel_event: Any = None,
    *,
    ask_approval: Callable[..., Any] | None = None,
    fresh_context: dict[str, str] | None = None,
) -> dict[str, Any]:
    ctx = fresh_context or {}
    return {
        "goal": goal,
        "on_step": on_step,
        "on_message": on_message,
        "ask_user": ask_user,
        "ask_approval": ask_approval,
        "cancel_event": cancel_event,
        "turn": 0,
        "history": history,
        "plan": [],
        "plan_step": 0,
        "plan_reasoning": "",
        "next_action": {},
        "done": False,
        "current_url": ctx.get("current_url", ""),
        "page_title": ctx.get("current_page_title", ""),
        "page_text": "",
        "_opened_app_name": ctx.get("current_app", ""),
        "screen_elements": "",
        "installed_apps": installed_apps,
        "shortcuts_raw": "",
        "browser_launched": False,
        "findings": [],
        "step_routed": False,
        "result": "",
        "error": "",
        "session_context": session_context,
    }


def _record_outcome(goal: str, memory: SessionMemory, final: dict[str, Any]) -> None:
    if not final.get("result") or final.get("error"):
        return

    full_history = final.get("history", [])
    final_url = final.get("current_url", "")
    memory.current_url = final_url
    memory.current_page_title = final.get("page_title", "")

    final_domain = extract_domain(final_url)
    if final_domain:
        record_playbook(domain=final_domain, history=full_history, post_login_url=final_url)
    elif final.get("_opened_app_name"):
        record_native_macro(goal=goal, app_name=str(final.get("_opened_app_name")), history=full_history)
