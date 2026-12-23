from __future__ import annotations

import logging
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

from src.graph.config import Action, HistoryEntry, LokiState
from src.graph.instant import InstantActionError, execute_instant_action
from src.graph.safety_gate import evaluate_action, is_affirmative
from src.graph.tool_registry import get_native_tools, live_title, live_url
from src.tools.utils.safari import read_safari_front_document
from src.tools.utils.ax_locator import activate_app, activate_pid, find_app_pid, wait_for_safari_ready
from src.tools.utils.cgevent_poster import execution_mode, get_poster
from src.skills.web_search_skill import open_in_safari
from src.tools.macui_tools import AXLocatorClickTool, AXLocatorSetValueTool
from src.tools.research_tools import WebSearchTool, FetchPageContentTool
from src.agents.content_agent import ContentAgent
from src.skills import find_skill_by_name
from src.knowledge.app_knowledge import AppKnowledge
from src.memory import SessionMemory
from src.runtime_policy import LOCAL_GRAPH_ACTIONS, OFFLINE_BLOCKED, strict_offline
from src.knowledge.site_knowledge import SiteKnowledge

LOGGER = logging.getLogger(__name__)

_DEFAULT_WAIT_SECONDS = 2
_RECORDED_RESULT_CHARS = 200
_REPORTED_RESULT_CHARS = 120
_TARGET_PREVIEW_CHARS = 60
_PASSWORD_PLACEHOLDER = "{{password}}"
_PASSWORD_MASK = "••••••••"

_SHORTCUTS_CACHE: dict[str, str] = {}


def _resolve_locator(index_str: str, locator_map: dict[str, Any] | None) -> str | None:
    if not locator_map:
        return None
    idx = index_str.strip().strip("[]")
    if not idx.isdigit():
        return None
    num = int(idx)
    return locator_map.get(str(num)) or locator_map.get(f"{num:02d}") or locator_map.get(idx)


def _resolve_coords(index_str: str, state: LokiState) -> tuple[int, int, str] | None:
    idx = index_str.strip().strip("[]")
    if not idx.isdigit():
        return None
    key = str(int(idx))
    coords_map = state.get("_element_coords_map") or {}
    entry = coords_map.get(key)
    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
        label = str(entry[2]) if len(entry) >= 3 else key
        return int(entry[0]), int(entry[1]), label
    return None


def _resolve_element(index_str: str, elements: str) -> str:
    idx = index_str.strip().strip("[]")
    if not idx.isdigit():
        return index_str
    target_idx = int(idx)
    for line in elements.splitlines():
        line = line.strip()
        if line.startswith(f"[{target_idx}]") or line.startswith(f"[{target_idx:02d}]"):
            match = re.search(r'\[\d+\]\s+(?:<[^>]+>\s+)?(?:\w+:\s*)?"([^"]+)"', line)
            if match:
                return match.group(1).strip()
            parts = re.split(r"^\[\d+\]", line, maxsplit=1)
            if len(parts) > 1:
                cleaned = re.sub(r"<[^>]+>", "", parts[1]).strip()
                cleaned = re.sub(r"\[static\]", "", cleaned, flags=re.I).strip()
                cleaned = re.sub(r"^(button|link|input|text|item):\s*", "", cleaned, flags=re.I).strip()
                cleaned = cleaned.strip('"').strip("'").strip()
                if cleaned:
                    return cleaned[:60]
    return index_str


def _target_pid(state: LokiState) -> int | None:
    app_name = state.get("_opened_app_name", "")
    return find_app_pid(app_name) if app_name else None


def _ensure_app_focused(state: LokiState) -> None:
    if execution_mode() == "background":
        return
    app_name = state.get("_opened_app_name", "")
    if app_name:
        activate_app(app_name)


def _human_label(action: str, decision: Action, screen_elements: str = "") -> str:
    if action == "navigate":
        url = decision.get("url", "")
        domain = urllib.parse.urlparse(url).netloc or url
        return f"Navigating to {domain}"
    if action == "click":
        raw = decision.get("selector", decision.get("target", "element"))
        return f"Clicking {_resolve_element(raw, screen_elements)}"
    if action == "type_text":
        txt = decision.get("text", "")
        sel = decision.get("selector", "")
        resolved_sel = _resolve_element(sel, screen_elements) if sel else ""
        is_secret = txt.strip() == "{{password}}" or "password" in (sel + " " + resolved_sel).lower()
        label = '"••••••••"' if is_secret else (f'"{txt[:30]}"' if txt else "text")
        if sel:
            return f"Typing {label} into {resolved_sel}"
        return f"Typing {label}"
    if action == "type_content":
        return f"Writing {decision.get('description', 'content')[:40]}"
    if action == "key_combo":
        return f"Pressing {decision.get('combo', 'keys')}"
    if action == "open_app":
        return f"Opening {decision.get('name', 'app')}"
    if action == "wait":
        return f"Waiting {decision.get('seconds', 2)}s"
    if action == "scroll":
        return f"Scrolling {decision.get('direction', 'down')}"
    if action == "read_page":
        return "Reading page content"
    if action == "web_search":
        return f"Searching the web for {decision.get('query', '')[:40]}"
    if action == "read_url":
        domain = urllib.parse.urlparse(decision.get("url", "")).netloc or decision.get("url", "")
        return f"Reading {domain}"
    if action == "write_content":
        return f"Writing {decision.get('description', 'content')[:40]} to {decision.get('destination', 'target')}"
    if action == "ask_user":
        return "Asking user for input"
    if action == "done":
        return "Task complete"
    return f"Action: {action}"


def _handle_navigate(
    decision: Action,
    state: LokiState,
    updates: dict[str, Any],
    bt: dict[str, Any] | None = None,
) -> tuple[str, bool]:
    url = decision.get("url", "")

    open_in_safari(url)
    wait_for_safari_ready(timeout=1.5)
    updates["current_url"] = ""
    updates["_opened_app_name"] = "Safari"
    return f"Opened {url} in Safari", False


def _handle_click(
    decision: Action,
    state: LokiState,
    updates: dict[str, Any],
    bt: dict[str, Any] | None = None,
    nt: dict[str, Any] | None = None,
) -> str:
    nt = nt or {}
    raw_sel = decision.get("selector") or decision.get("target", "")
    elements_str = state.get("screen_elements", "")
    selector = _resolve_element(raw_sel, elements_str)

    _ensure_app_focused(state)
    pid = _target_pid(state)

    exact_locator = _resolve_locator(raw_sel, state.get("_locator_map"))
    if exact_locator:
        res = AXLocatorClickTool().run_for_pid(exact_locator, target_pid=pid)
        if "Error" not in res and "no element found" not in res:
            if (state.get("_opened_app_name") or "").lower() == "safari":
                wait_for_safari_ready(timeout=1.2)
            return res

    coords = _resolve_coords(raw_sel, state)
    if coords is not None:
        cx, cy, label = coords
        post_res = get_poster().click(cx, cy, target_pid=pid)
        if not post_res.ok and pid is not None and post_res.error.startswith("off_target_window"):
            if activate_pid(pid, wait_timeout=0.4):
                post_res = get_poster().click(cx, cy, target_pid=pid)
        if post_res.ok:
            if (state.get("_opened_app_name") or "").lower() == "safari":
                wait_for_safari_ready(timeout=1.2)
            return f"Clicked '{label}' at ({cx},{cy}) ({post_res.via})"
        if post_res.error.startswith("off_target_window"):
            return f"Error: {post_res.error}"
        try:
            import pyautogui

            pyautogui.click(cx, cy)
            if (state.get("_opened_app_name") or "").lower() == "safari":
                wait_for_safari_ready(timeout=1.2)
            return f"Clicked '{label}' at ({cx},{cy})"
        except Exception as exc:
            LOGGER.debug("act: coordinate click fallback failed: %s", exc)

    res = AXLocatorClickTool().run_for_pid(selector, target_pid=pid)
    if "Error" not in res and "no element found" not in res:
        if (state.get("_opened_app_name") or "").lower() == "safari":
            wait_for_safari_ready(timeout=1.2)
        return res

    click_tool = nt.get("click") or nt.get("click_label")
    if click_tool is not None:
        return click_tool._run(selector)
    return f"Error: could not click '{selector}'"


def _handle_read_page(updates: dict[str, Any], nt: dict[str, Any]) -> str:
    try:
        title, safari_text = read_safari_front_document()
        if safari_text:
            if title:
                updates["page_title"] = title
            updates["page_text"] = safari_text[:6000]
            return f"Read Safari page ({len(safari_text)} chars)"
    except Exception:
        pass
    screen_text = nt["screen_map"]._run("")
    if screen_text:
        updates["page_text"] = screen_text[:6000]
    return screen_text


def _append_finding(state: LokiState, updates: dict[str, Any], kind: str, source: str, content: str) -> None:
    findings = list(state.get("findings", []))
    findings.append({"type": kind, "query_or_url": source, "content": content})
    updates["findings"] = findings


def _handle_web_search(decision: Action, state: LokiState, updates: dict[str, Any]) -> str:
    query = decision.get("query", "")

    result = WebSearchTool()._run(query)
    _append_finding(state, updates, "search", query, result)
    return result


def _handle_read_url(decision: Action, state: LokiState, updates: dict[str, Any]) -> str:
    url = decision.get("url", "")

    result = FetchPageContentTool()._run(url)
    _append_finding(state, updates, "read", url, result)
    updates["current_url"] = live_url()
    updates["page_title"] = live_title()
    if not result.startswith("Error"):
        updates["page_text"] = result
    return result


def _handle_type_text(
    decision: Action,
    state: LokiState,
    bt: dict[str, Any] | None = None,
    nt: dict[str, Any] | None = None,
) -> str:
    nt = nt or {}
    text = decision.get("text", "")
    raw_sel = decision.get("selector", "")
    elements_str = state.get("screen_elements", "")
    selector = _resolve_element(raw_sel, elements_str)

    is_secret = text.strip() == "{{password}}" or "password" in (raw_sel + " " + selector).lower()
    if text.strip() == "{{password}}":
        try:
            resolved_pw = SiteKnowledge().resolve_password_for_domain(
                state.get("current_url") or state.get("goal", "")
            )
            if resolved_pw:
                text = resolved_pw
                is_secret = True
        except Exception as exc:
            LOGGER.debug("act: password resolution skipped: %s", exc)

    _ensure_app_focused(state)
    time.sleep(0.05)
    res = ""
    if selector or raw_sel:
        exact_locator = _resolve_locator(raw_sel, state.get("_locator_map"))
        target_loc = exact_locator or selector
        set_res = AXLocatorSetValueTool()._run(f"{target_loc} ||| {text}")
        if "Error" not in set_res:
            res = set_res
        else:
            coords = _resolve_coords(raw_sel, state)
            if coords is not None:
                post_res = get_poster().click(coords[0], coords[1], target_pid=_target_pid(state))
                if post_res.ok:
                    time.sleep(0.15)
            else:
                AXLocatorClickTool()._run(target_loc)
                time.sleep(0.15)
    if not res:
        type_tool = nt["type"]
        pid = _target_pid(state)
        if hasattr(type_tool, "run_for_pid"):
            res = type_tool.run_for_pid(text, target_pid=pid)
        else:
            res = type_tool._run(text)
    if is_secret and text and text != "{{password}}":
        res = res.replace(text, "••••••••")
    step_and_goal = f"{state.get('goal', '')} {' '.join(state.get('plan', []))}".lower()
    if "Error" not in res and any(w in step_and_goal for w in ("search", "look up", "find", "google")):
        time.sleep(0.15)
        key_tool = nt["key_combo"]
        pid = _target_pid(state)
        if hasattr(key_tool, "run_for_pid"):
            key_tool.run_for_pid("return", target_pid=pid)
        else:
            key_tool._run("return")
        res += " and pressed return"
    return res


def _generate_content(state: LokiState, description: str) -> str:
    agent = ContentAgent()
    findings = state.get("findings", [])
    if findings:
        return agent.generate_from_findings(
            description, findings, state.get("page_text", "")
        )
    if state.get("page_text"):
        return agent.generate_with_context(description, state.get("page_text"))
    return agent.generate(description)


def _handle_type_content(decision: Action, state: LokiState, nt: dict[str, Any]) -> str:
    desc = decision.get("description", "")
    text = _generate_content(state, desc)
    LOGGER.info("Generated content (%d chars): %s…", len(text), text[:80])
    return nt["type"]._run(text)


def _derive_title(state: LokiState, description: str) -> str:
    source = description or state.get("goal", "") or "Loki note"
    title = re.sub(r"\s+", " ", source).strip().strip(".")
    return title[:60] or "Loki note"


def _write_note(title: str, text: str) -> str:
    skill = find_skill_by_name("notes")
    if skill is None:
        return "Error: notes skill unavailable"
    try:
        return skill.execute("create_note", {"title": title, "body": text})
    except Exception as exc:
        LOGGER.warning("write_content: notes skill failed: %s", exc)
        return f"Error: could not create note: {exc}"


def _draft_email(subject: str, text: str) -> str:
    skill = find_skill_by_name("mail")
    if skill is None:
        return "Error: mail skill unavailable"
    try:
        return skill.execute("draft_email", {"subject": subject, "body": text})
    except Exception as exc:
        LOGGER.warning("write_content: mail skill failed: %s", exc)
        return f"Error: could not draft email: {exc}"


def _write_file(title: str, text: str) -> str:
    base = re.sub(r"[^\w\s-]", "", title).strip()
    base = re.sub(r"\s+", "_", base)[:60] or "loki_note"
    documents = Path.home() / "Documents"
    documents.mkdir(parents=True, exist_ok=True)
    path = documents / f"{base}.md"
    counter = 1
    while path.exists():
        path = documents / f"{base}_{counter}.md"
        counter += 1
    try:
        path.write_text(text, encoding="utf-8")
    except Exception as exc:
        LOGGER.warning("write_content: file write failed: %s", exc)
        return f"Error: could not write file: {exc}"
    return f"Saved {len(text)} chars to {path}"


def _handle_write_content(
    decision: Action, state: LokiState, nt: dict[str, Any]
) -> str:
    destination = (decision.get("destination") or "").strip().lower()
    description = decision.get("description", "")

    text = _generate_content(state, description)
    title = _derive_title(state, description)
    LOGGER.info(
        "write_content: destination=%s, generated %d chars for: %s",
        destination, len(text), description[:60],
    )

    if destination in ("note", "notes", "apple notes", "notes app"):
        return _write_note(title, text)
    if destination in ("email", "mail", "email draft", "draft", "draft an email"):
        return _draft_email(title, text)
    if destination in ("pages", "apple pages", "pages creator studio", "pages doc", "pages document"):
        doc_skill = find_skill_by_name("documents")
        if doc_skill is not None:
            try:
                return doc_skill.execute("create_pages_document", {"title": title, "body": text})
            except Exception as exc:
                LOGGER.warning("write_content: pages skill failed: %s", exc)
    if destination in ("clipboard", "pasteboard", "copy"):
        sys_skill = find_skill_by_name("system_control")
        if sys_skill is not None:
            try:
                return sys_skill.execute("set_clipboard", {"text": text})
            except Exception as exc:
                LOGGER.warning("write_content: clipboard skill failed: %s", exc)
    if destination in ("file", "document", "documents", "disk"):
        return _write_file(title, text)
    return nt["type"]._run(text)


def _handle_key_combo(decision: Action, state: LokiState, nt: dict[str, Any]) -> str:
    combo = decision.get("combo", "")
    if not state.get("current_url"):
        _ensure_app_focused(state)
    key_tool = nt["key_combo"]
    pid = _target_pid(state)
    if hasattr(key_tool, "run_for_pid"):
        result = key_tool.run_for_pid(combo, target_pid=pid)
    else:
        result = key_tool._run(combo)
    time.sleep(0.3)
    return result


def _handle_open_app(decision: Action, state: LokiState, updates: dict[str, Any], nt: dict[str, Any]) -> str:
    name = decision.get("name", "")

    apps = state.get("installed_apps") or nt["find_apps"]._run("").strip().splitlines()
    exact, err = AppKnowledge().resolve_app(name, custom_apps=apps)
    if not exact:
        err_msg = err or f"Unknown application: {name!r}"
        LOGGER.warning("act open_app '%s' rejected: %s", name, err_msg)
        return f"Error: {err_msg}"

    if hasattr(nt.get("open_app"), "installed_apps"):
        nt["open_app"].installed_apps = apps

    result = nt["open_app"]._run(exact)
    plan = state.get("plan") or []
    is_single_open_step = len(plan) <= 1

    shortcuts = ""
    if not is_single_open_step:
        activate_app(exact, wait_timeout=0.8)
        if exact in _SHORTCUTS_CACHE:
            shortcuts = _SHORTCUTS_CACHE[exact]
        else:
            try:
                shortcuts = nt["shortcuts"]._run(exact)
                _SHORTCUTS_CACHE[exact] = shortcuts
            except Exception:
                pass

    updates["installed_apps"] = apps
    updates["shortcuts_raw"] = shortcuts
    updates["current_url"] = ""
    updates["_opened_app_name"] = exact
    return result


def _handle_scroll(decision: Action, state: LokiState, nt: dict[str, Any]) -> str:
    scroll_tool = nt["scroll"]
    direction = decision.get("direction", "down")
    pid = _target_pid(state)
    if hasattr(scroll_tool, "run_for_pid"):
        return scroll_tool.run_for_pid(direction, target_pid=pid)
    return scroll_tool._run(direction)


def _handle_ask_user(decision: Action, state: LokiState, updates: dict[str, Any]) -> str:
    question = decision.get("question", "I need more information to proceed.")
    ask_fn = state.get("ask_user")
    if ask_fn:
        answer = ask_fn(question)
        updates["user_answer"] = answer
        return f"User answered: {answer}" if answer else "No answer from user"

    updates["user_answer"] = ""
    return "Cannot ask user (not running interactively)"


def _dispatch(
    action: str,
    decision: Action,
    state: LokiState,
    updates: dict[str, Any],
    bt: dict[str, Any],
    nt: dict[str, Any],
) -> tuple[str, bool]:
    if action == "navigate":
        return _handle_navigate(decision, state, updates, bt)
    if action == "click":
        return _handle_click(decision, state, updates, bt, nt), False
    if action == "read_page":
        if strict_offline():
            return f"Read {len(state.get('page_text') or '')} characters from local Accessibility.", False
        res = _handle_read_page(updates, nt)
        page_text = str(updates.get("page_text") or "")
        if page_text:
            src = str(updates.get("page_title") or state.get("current_url") or "Safari page")
            _append_finding(state, updates, "read", src, page_text[:2000])
        return res, False
    if action == "web_search":
        return _handle_web_search(decision, state, updates), False
    if action == "read_url":
        return _handle_read_url(decision, state, updates), False
    if action == "write_content":
        return _handle_write_content(decision, state, nt), False
    if action == "type_text":
        return _handle_type_text(decision, state, bt, nt), False
    if action == "type_content":
        return _handle_type_content(decision, state, nt), False
    if action == "key_combo":
        return _handle_key_combo(decision, state, nt), False
    if action == "open_app":
        return _handle_open_app(decision, state, updates, nt), False
    if action == "wait":
        return nt["wait"]._run(str(decision.get("seconds", _DEFAULT_WAIT_SECONDS))), False
    if action == "scroll":
        return _handle_scroll(decision, state, nt), False
    if action == "ask_user":
        return _handle_ask_user(decision, state, updates), False
    if action in ("done", "fail"):
        result = decision.get("summary", decision.get("reason", "Finished"))
        updates["result"] = result
        return result, False
    return f"Unknown action: {action}", False


def _is_secret_entry(action: str, decision: Action, result: Any) -> bool:
    return action == "type_text" and (
        decision.get("text", "").strip() == _PASSWORD_PLACEHOLDER
        or "password" in str(decision.get("selector", "")).lower()
        or _PASSWORD_MASK in str(result)
    )


def _target_label(decision: Action, safe_text: str) -> str:
    return (
        decision.get("url")
        or decision.get("target")
        or decision.get("name")
        or decision.get("query")
        or safe_text[:_TARGET_PREVIEW_CHARS]
        or decision.get("description", "")[:_TARGET_PREVIEW_CHARS]
        or decision.get("combo")
        or decision.get("direction")
        or ""
    )


def _history_entry(action: str, decision: Action, result: Any) -> tuple[HistoryEntry, str]:
    raw_text = decision.get("text", "")
    safe_text = _PASSWORD_PLACEHOLDER if _is_secret_entry(action, decision, result) else raw_text
    target = _target_label(decision, safe_text)
    entry: HistoryEntry = {"action": action, "target": target, "result": str(result)[:_RECORDED_RESULT_CHARS]}
    if decision.get("url"):
        entry["url"] = decision["url"]
    if decision.get("selector"):
        entry["selector"] = decision["selector"]
    if decision.get("text"):
        entry["text"] = safe_text
    return entry, target


def _record_and_notify(state: LokiState, action: str, target: str, result: Any) -> None:
    try:
        SessionMemory().record_action("graph", action, target, str(result)[:_RECORDED_RESULT_CHARS])
    except Exception:
        pass

    on_step = state.get("on_step")
    if on_step:
        try:
            on_step(action, target, str(result)[:_REPORTED_RESULT_CHARS])
        except Exception:
            pass


def _resolve_snapshot(index_str: str, state: LokiState) -> dict[str, Any] | None:
    idx = index_str.strip().strip("[]")
    if not idx.isdigit():
        return None
    snapshots = state.get("_element_snapshots") or {}
    key = str(int(idx))
    snap = snapshots.get(key) or snapshots.get(f"{int(idx):02d}") or snapshots.get(idx)
    return snap if isinstance(snap, dict) else None


def _find_focused_snapshot(state: LokiState) -> dict[str, Any] | None:
    snapshots = state.get("_element_snapshots") or {}
    if not isinstance(snapshots, dict):
        return None
    for snap in snapshots.values():
        if isinstance(snap, dict) and snap.get("focused"):
            return snap
    return None


def check_safety_gate(action: str, decision: Action, state: LokiState) -> str | None:
    raw_sel = str(decision.get("selector") or decision.get("target") or "")
    resolved_label = _resolve_element(raw_sel, state.get("screen_elements", "")) if action == "click" else ""
    snapshot = _resolve_snapshot(raw_sel, state) if action == "click" else None
    target_app = str(state.get("_opened_app_name") or "")
    focused_element = _find_focused_snapshot(state) if action == "key_combo" else None
    verdict = evaluate_action(
        action,
        dict(decision),
        resolved_label=resolved_label,
        element_snapshot=snapshot,
        target_app=target_app,
        focused_element=focused_element,
    )
    if verdict.decision == "allow":
        return None
    if verdict.decision == "deny":
        LOGGER.warning("safety_gate denied %s: %s", action, verdict.reason)
        return f"Blocked by safety gate: {verdict.reason}"

    cancel_ev = state.get("cancel_event")
    ask_approval = state.get("ask_approval")
    if ask_approval is not None:
        approval = verdict.approval
        if approval is None:
            from src.graph.safety_gate import make_approval_request

            approval = make_approval_request(
                action=f"Confirm {action}",
                action_kind=action,
                target_app=target_app,
                detail=verdict.prompt or verdict.reason or f"Confirm {action}",
                reversible="unknown",
                confirm_label="Allow",
            )
        response = ask_approval(approval)
        if cancel_ev is not None and cancel_ev.is_set():
            LOGGER.info("safety_gate expired by cancellation for %s", action)
            return f"Cancelled by user: {verdict.reason}"
        approved = False
        if isinstance(response, dict):
            approved = response.get("approval_id") == approval.id and response.get("approved") is True
        elif isinstance(response, bool):
            approved = response
        if approved:
            LOGGER.info("safety_gate approval %s confirmed by user for %s", approval.id[:8], action)
            return None
        LOGGER.info("safety_gate approval %s declined or mismatched for %s: %s", approval.id[:8], action, verdict.reason)
        return f"Cancelled by user: {verdict.reason}"

    ask_fn = state.get("ask_user")
    if ask_fn is None:
        LOGGER.warning("safety_gate requires confirmation for %s (no interactive ask_user): %s", action, verdict.reason)
        return f"Blocked by safety gate (confirmation required): {verdict.reason}"

    answer = ask_fn(verdict.prompt or f"Confirm {action}? (yes/no)")
    if cancel_ev is not None and cancel_ev.is_set():
        LOGGER.info("safety_gate expired by cancellation for %s", action)
        return f"Cancelled by user: {verdict.reason}"
    if is_affirmative(str(answer or "")):
        LOGGER.info("safety_gate confirmed by user for %s", action)
        return None

    LOGGER.info("safety_gate declined by user for %s: %s", action, verdict.reason)
    return f"Cancelled by user: {verdict.reason}"


def act_node(state: LokiState, *, instant: bool = False) -> dict[str, Any]:
    cancel_ev = state.get("cancel_event")
    if cancel_ev is not None and cancel_ev.is_set():
        return {
            "done": True,
            "error": "Cancelled by user",
            "result": "Cancelled by user.",
        }

    decision = state.get("next_action", {})
    action = decision.get("action", "done")
    if strict_offline() and action not in LOCAL_GRAPH_ACTIONS:
        return {"done": True, "error": OFFLINE_BLOCKED, "result": OFFLINE_BLOCKED}
    history = list(state.get("history", []))

    LOGGER.info("act: %s", decision)
    updates: dict[str, Any] = {}

    blocked_msg = check_safety_gate(action, decision, state)
    if blocked_msg is not None:
        entry, target = _history_entry(action, decision, blocked_msg)
        history.append(entry)
        _record_and_notify(state, action, target, blocked_msg)
        updates["history"] = history
        if instant:
            updates.update(result=blocked_msg, error=blocked_msg)
        return updates

    if cancel_ev is not None and cancel_ev.is_set():
        return {"done": True, "error": "Cancelled by user", "result": "Cancelled by user."}

    try:
        if instant:
            cancelled = cancel_ev.is_set if cancel_ev is not None else None
            result, is_blocked = execute_instant_action(decision, cancelled=cancelled), False
        else:
            result, is_blocked = _dispatch(action, decision, state, updates, {}, get_native_tools())
    except InstantActionError as exc:
        result, is_blocked = str(exc), False
        updates["error"] = result
    except Exception as exc:
        result = "Could not complete the instant command." if instant else f"Error: {exc}"
        is_blocked = False
        if instant:
            updates["error"] = result
        LOGGER.error("act failed: %s", exc)

    if is_blocked:
        history.append({"action": "navigate", "target": decision.get("url", ""), "result": result})
        updates["history"] = history
        return updates

    on_message = state.get("on_message")
    if on_message and action != "ask_user" and not (instant and updates.get("error")):
        on_message("step", _human_label(action, decision, state.get("screen_elements", "")))

    entry, target = _history_entry(action, decision, result)
    history.append(entry)
    _record_and_notify(state, action, target, result)

    LOGGER.info("act result: %s", str(result)[:_REPORTED_RESULT_CHARS])
    updates["history"] = history
    if instant:
        updates["result"] = result
    return updates
