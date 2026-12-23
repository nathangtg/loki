from __future__ import annotations

import logging
from collections import Counter
from typing import Any
from urllib.parse import urlparse

from src.graph.config import (
    MAX_TURNS,
    PROMPT_COMPRESSION_ENABLED,
    SPECULATIVE_UI_GATE,
    TERSE_SYSTEM_ENABLED,
    Finding,
    HistoryEntry,
    LokiState,
)
from src.graph.grammars import extract_element_indices, grammar_for_step
from src.graph.history import is_summary_entry, summarize_if_needed
from src.graph.llm import call_llm, extract_json
from src.graph.prompt_utils import (
    compress_elements,
    compress_page_text,
    narrow_elements_iterative,
    propose_speculative_click,
    rank_elements,
)
from src.graph.prompts import REASON_SYSTEM, TERSE_REASON_SYSTEM
from src.knowledge.app_knowledge import AppKnowledge
from src.knowledge.site_knowledge import SiteKnowledge
from src.runtime_policy import OfflinePolicyError, strict_offline

LOGGER = logging.getLogger(__name__)

_MAX_ELEMENTS = 25
_RANK_TOP_K = 10
_ITERATIVE_THRESHOLD = 40

_APP_LIST_LIMIT = 40
_HISTORY_WINDOW = 4
_HISTORY_RESULT_CHARS = 80
_HISTORY_TARGET_CHARS = 40
_LOOP_WINDOW = 8
_LOOP_REPEATS = 3
_FINDINGS_WINDOW = 3
_FINDING_HEAD_CHARS = 80
_FINDING_CONTENT_CHARS = 900
_PAGE_TEXT_READ_CHARS = 1500
_PAGE_TEXT_PROMPT_CHARS = 500
_ACTION_NUM_PREDICT = 512


def _build_history_summary(history: list[HistoryEntry]) -> tuple[str, set[str]]:
    summary_entries = [h for h in history if is_summary_entry(h)]
    history = [h for h in history if not is_summary_entry(h)]

    history_lines = []
    for i, h in enumerate(history[-_HISTORY_WINDOW:]):
        res_short = str(h.get("result", ""))[:_HISTORY_RESULT_CHARS]
        history_lines.append(f"  {i+1}. {h.get('action')} {h.get('target', '')[:_HISTORY_TARGET_CHARS]} → {res_short}")
    history_block = "\n".join(history_lines) if history_lines else "  (none)"
    if summary_entries:
        earlier = str(summary_entries[0].get("result", "")).replace("\n", "; ")
        history_block = f"  EARLIER: {earlier}\n{history_block}"

    failed_targets: set[str] = set()
    if len(history) >= _LOOP_REPEATS:
        target_counts = Counter(
            (h.get("action"), h.get("target", "")) for h in history[-_LOOP_WINDOW:]
        )
        for (act, tgt), count in target_counts.items():
            if count >= _LOOP_REPEATS and tgt:
                failed_targets.add(tgt)

        recent = [(h.get("action"), h.get("target", "")) for h in history[-_LOOP_REPEATS:]]
        if len(set(recent)) == 1 and recent[0][1]:
            LOGGER.warning("Loop detected: %s repeated %dx", recent[0], _LOOP_REPEATS)
            failed_targets.add(recent[0][1])

    return history_block, failed_targets


def _prepare_element_list(
    raw_elements: str, is_native: bool, current_step: str, goal: str
) -> str:
    if not raw_elements.strip():
        return ""

    lines = raw_elements.strip().split("\n")
    if len(lines) > _ITERATIVE_THRESHOLD:
        capped = narrow_elements_iterative(
            lines, current_step=current_step, goal=goal, top_k=_RANK_TOP_K
        )
    elif len(lines) > _MAX_ELEMENTS:
        if is_native:
            interactable = [line for line in lines if "[static]" not in line]
            static_labeled = [line for line in lines if "[static]" in line and line.strip()]
            budget = max(0, _MAX_ELEMENTS - len(interactable))
            capped = interactable[:_MAX_ELEMENTS] + static_labeled[:budget]
        else:
            form = [line for line in lines if any(k in line for k in ("<input", "<button", "<select", "<textarea"))]
            other = [line for line in lines if line not in form]
            budget = max(0, _MAX_ELEMENTS - len(form))
            capped = form + other[:budget]

        if len(capped) > _RANK_TOP_K:
            capped = rank_elements(capped, current_step=current_step, goal=goal, top_k=_RANK_TOP_K)
    else:
        capped = lines

    return "\n".join(compress_elements(capped))


def _format_findings(findings: list[Finding]) -> str:
    if not findings:
        return ""
    parts: list[str] = []
    for f in findings[-_FINDINGS_WINDOW:]:
        kind = f.get("type", "read")
        head = str(f.get("query_or_url", ""))[:_FINDING_HEAD_CHARS]
        content = str(f.get("content", ""))[:_FINDING_CONTENT_CHARS]
        parts.append(f"[{kind}] {head}\n{content}")
    return "\n\n".join(parts)


def _native_context(state: LokiState, goal: str, current_step: str = "") -> str:
    if strict_offline():
        return f"MODE: strict offline, read-only Accessibility. Do not operate apps or browse.\n\nGOAL: {goal}\n"
    text = "MODE: native desktop app (use open_app, click, type_text, key_combo — NOT navigate or read_page)\n"
    app_already_open = bool(state.get("_opened_app_name")) and "open" not in (current_step or "").lower()
    if not app_already_open:
        try:
            text += f"\n{AppKnowledge().format_for_prompt(limit=_APP_LIST_LIMIT)}\n"
        except Exception:
            pass
    text += f"\nGOAL: {goal}\n"
    shortcuts = state.get("shortcuts_raw", "")
    if shortcuts:
        text += f"\nKEYBOARD SHORTCUTS:\n{shortcuts}\n"
    return text


def _web_context(goal: str, cur_url: str, elements: str) -> str:
    text = f"GOAL: {goal}\n"
    try:
        sk = SiteKnowledge()
        known_url = sk.resolve_site_url(goal)
        if known_url and urlparse(known_url).netloc != urlparse(cur_url or "").netloc:
            text += f"\nTARGET URL: {known_url}\n"

        cred_ctx = sk.get_credential_context(cur_url, elements)
        if cred_ctx:
            text += f"\n{cred_ctx}\n"
            LOGGER.info("reason: injected credentials for %s", cur_url[:40])
    except Exception as exc:
        LOGGER.debug("Site knowledge lookup failed: %s", exc)
    return text


def _research_section(state: LokiState) -> str:
    text = ""
    findings_block = _format_findings(state.get("findings", []))
    if findings_block:
        text += f"\nRESEARCH FINDINGS:\n{findings_block}\n"
    user_answer = state.get("user_answer", "")
    if user_answer:
        text += f"\nUSER ANSWER: {user_answer}\n"
    return text


def _progress_section(
    state: LokiState, current_step: str, is_native: bool, history_block: str, cur_url: str
) -> str:
    text = ""
    if current_step:
        text += f"\nCURRENT STEP: {current_step}\n"
    text += f"\nACTIONS SO FAR:\n{history_block}\n"
    if not is_native:
        text += f"\nURL: {cur_url}\n"
        text += f"Title: {state.get('page_title', '(none)')}\n"
    return text


def _page_text_section(state: LokiState, current_step: str, elements: str) -> str:
    page_text = state.get("page_text", "")
    step_lower = current_step.lower() if current_step else ""
    skip_page_text = "click" in step_lower and "navigate" not in step_lower and bool(elements.strip())
    if not page_text.strip() or skip_page_text:
        return ""
    text_for_prompt = page_text[:_PAGE_TEXT_READ_CHARS]
    if PROMPT_COMPRESSION_ENABLED:
        text_for_prompt = compress_page_text(text_for_prompt)
    return f"\nPAGE TEXT:\n{text_for_prompt[:_PAGE_TEXT_PROMPT_CHARS]}\n"


def _screen_section(state: LokiState, elements: str, failed_targets: set[str]) -> str:
    text = ""
    if elements.strip():
        text += f"\nINTERACTIVE ELEMENTS:\n{elements}\n"
    ui_delta = state.get("ui_delta_summary", "")
    if ui_delta:
        text += f"\nUI DELTA: {ui_delta}\n"
    if failed_targets:
        avoid_list = ", ".join(sorted(failed_targets))
        text += f"\nWARNING: You already tried {avoid_list} multiple times without progress. DO NOT click those again. Pick a DIFFERENT element.\n"
    return text


def _last_action_hint(state: LokiState) -> str:
    history = state.get("history", [])
    if not history:
        return ""
    last_entry = history[-1]
    if last_entry.get("action") == "type_text" and "pressed return" not in str(last_entry.get("result", "")).lower():
        return (
            '\nIMPORTANT: You JUST typed text in the previous turn. '
            'If it was a search or form input, press return now with {"action":"key_combo","combo":"return"}.\n'
        )
    if last_entry.get("action") == "read_page" and str(state.get("page_text") or "").strip():
        return (
            '\nIMPORTANT: You JUST read the content above (shown in PAGE TEXT and RESEARCH FINDINGS). '
            'Do NOT call read_page again or click unrelated navigation controls if the content already answers the goal. '
            'Finish now with {"action":"done","summary":"..."} based on the text you read.\n'
        )
    if (
        last_entry.get("action") == "open_app"
        and "error" not in str(last_entry.get("result", "")).lower()
        and len(state.get("plan") or []) <= 1
    ):
        return (
            '\nIMPORTANT: You ALREADY opened the app in ACTIONS SO FAR and the goal is complete. '
            'Do NOT call open_app again — output {"action":"done","summary":"Opened application."}.\n'
        )
    return ""


def _assemble_prompt(
    state: LokiState,
    current_step: str,
    is_native: bool,
    history_block: str,
    elements: str,
    failed_targets: set[str],
) -> str:
    cur_url = state.get("current_url", "")
    goal = state.get("goal", "")
    context = (
        _native_context(state, goal, current_step=current_step)
        if is_native
        else _web_context(goal, cur_url, elements)
    )
    return "".join(
        [
            context,
            _research_section(state),
            _progress_section(state, current_step, is_native, history_block, cur_url),
            _page_text_section(state, current_step, elements),
            _screen_section(state, elements, failed_targets),
            _last_action_hint(state),
            "\nNext JSON action:",
        ]
    )


def reason_node(state: LokiState) -> dict[str, Any]:
    cancel_ev = state.get("cancel_event")
    if cancel_ev is not None and cancel_ev.is_set():
        return {
            "next_action": {"action": "fail", "reason": "Cancelled by user"},
            "done": True,
            "error": "Cancelled by user",
            "result": "Cancelled by user.",
        }

    turn = state.get("turn", 0)
    if turn >= MAX_TURNS:
        return {
            "next_action": {"action": "fail", "reason": "Max turns reached"},
            "done": True,
        }

    plan = state.get("plan", [])
    plan_step = state.get("plan_step", 0)
    current_step = plan[plan_step] if plan and plan_step < len(plan) else ""

    history = state.get("history", [])
    summarized = summarize_if_needed(history)
    history_block, failed_targets = _build_history_summary(summarized)

    cur_url = state.get("current_url", "")
    is_native = not bool(cur_url)
    raw_elements = state.get("screen_elements", "")
    elements = _prepare_element_list(raw_elements, is_native, current_step, state.get("goal", ""))

    user = _assemble_prompt(state, current_step, is_native, history_block, elements, failed_targets)

    on_message = state.get("on_message")
    step_text = current_step or state.get("goal", "")
    if on_message:
        on_message("thinking", step_text)

    screenshot_b64 = state.get("screenshot_b64", "")
    images = [screenshot_b64] if screenshot_b64 else None

    last_failed = bool(history) and any(
        w in str(history[-1].get("result", "")).lower()
        for w in ("error", "no element", "could not", "failed")
    )
    if SPECULATIVE_UI_GATE and not strict_offline() and not images and not last_failed:
        spec_action = propose_speculative_click(
            elements,
            current_step=current_step,
            goal=state.get("goal", ""),
            failed_targets=failed_targets,
        )
        if spec_action is not None:
            LOGGER.info("reason: speculative UI gate hit -> %s (0 LLM calls)", spec_action)
            return {"next_action": spec_action, "done": False, "turn": turn + 1}

    system_prompt = TERSE_REASON_SYSTEM if TERSE_SYSTEM_ENABLED else REASON_SYSTEM

    LOGGER.info(
        "reason prompt: %d + %d = %d chars, vision=%s",
        len(system_prompt),
        len(user),
        len(system_prompt) + len(user),
        bool(images),
    )

    valid_indices = extract_element_indices(elements)
    grammar = grammar_for_step(
        current_step,
        state.get("installed_apps"),
        valid_indices=valid_indices or None,
    )
    try:
        raw = call_llm(
            system_prompt,
            user,
            num_predict=_ACTION_NUM_PREDICT,
            images=images,
            temperature=0.0,
            grammar=grammar,
        )
        LOGGER.info("reason raw: %s", raw[:200])
        decision = extract_json(raw)

        if not decision:
            LOGGER.warning("reason: unparseable response, forcing read_page")
            return {
                "next_action": {"action": "read_page"},
                "done": False,
                "turn": turn + 1,
            }

        LOGGER.info("reason decision: %s", decision)
        is_done = decision.get("action") in ("done", "fail")
        update: dict[str, Any] = {"next_action": decision, "done": is_done, "turn": turn + 1}
        if is_done:
            update["result"] = str(decision.get("summary") or decision.get("reason") or "")
        if summarized is not history:
            update["history"] = summarized
        return update

    except OfflinePolicyError as exc:
        return {"done": True, "result": str(exc), "error": str(exc)}
    except Exception as exc:
        LOGGER.error("reason node failed: %s", exc)
        return {"next_action": {"action": "fail", "reason": str(exc)}, "done": True}
