from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

LOGGER = logging.getLogger(__name__)

_PLAYBOOK_DIR = Path(__file__).resolve().parent.parent.parent
_PLAYBOOK_FILE = _PLAYBOOK_DIR / "data" / "playbooks.json"

_LOGIN_ACTIONS = {"navigate", "click", "type_text", "key_combo"}
_MAX_ACTIONS = 20

def _load_playbooks() -> dict[str, Any]:
    if _PLAYBOOK_FILE.exists():
        try:
            with open(_PLAYBOOK_FILE, "r") as f:
                return json.load(f)
        except Exception as exc:
            LOGGER.warning("Failed to load playbooks: %s", exc)
    return {}


def _save_playbooks(data: dict[str, Any]) -> None:
    try:
        with open(_PLAYBOOK_FILE, "w") as f:
            json.dump(data, f, indent=2)
        LOGGER.info("Playbooks saved to %s", _PLAYBOOK_FILE)
    except Exception as exc:
        LOGGER.warning("Failed to save playbooks: %s", exc)


def extract_domain(url: str) -> str:
    try:
        parsed = urlparse(url)
        return parsed.netloc or ""
    except Exception:
        return ""


def _infer_target_domain(goal: str) -> str:
    known_sites_path = _PLAYBOOK_DIR / "data" / "known_sites.json"
    if not known_sites_path.exists():
        return ""

    try:
        with open(known_sites_path, "r") as f:
            data = json.load(f)
        sites = data.get("sites", {})
        goal_lower = goal.lower()
        for name, url in sites.items():
            if name.lower() in goal_lower:
                return extract_domain(url)
    except Exception:
        pass
    return ""


def record_playbook(domain: str, history: list[dict[str, Any]], post_login_url: str = "") -> None:
    if not domain or not history:
        return

    real_actions = [h for h in history if h.get("action") in ("click", "type_text", "key_combo")]
    if not real_actions:
        LOGGER.info("Skipping playbook recording for %s — no login actions (navigate-only)", domain)
        return

    playbooks = _load_playbooks()
    site = playbooks.get(domain, {})

    login_actions = []
    nav_actions = {}
    login_phase = True

    for h in history[:_MAX_ACTIONS]:
        action = h.get("action", "")
        if action not in _LOGIN_ACTIONS:
            continue

        step = {"action": action}
        if h.get("url"):
            step["url"] = h["url"]
        if h.get("target"):
            step["target"] = h["target"]
        if h.get("selector"):
            step["selector"] = h["selector"]

        if action == "type_text":
            selector = h.get("selector", "").lower()
            if "password" in selector:
                step["text"] = "{{password}}"
            elif any(k in selector for k in ("user", "name", "id", "email", "login")):
                step["text"] = "{{username}}"
            else:
                step["text"] = h.get("text", "")

        result = h.get("result", "").lower()

        if login_phase:
            login_actions.append(step)
            if any(w in result for w in ("dashboard", "welcome", "activity", "home", "courses")):
                login_phase = False
        else:
            if action == "click":
                target_text = h.get("target", "").replace("text=", "")
                if target_text:
                    nav_actions[target_text] = [step]

    if login_actions:
        site["login"] = login_actions
        site["recorded_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if post_login_url:
        site["post_login_url"] = post_login_url
    if nav_actions:
        existing_paths = site.get("known_paths", {})
        existing_paths.update(nav_actions)
        site["known_paths"] = existing_paths

    playbooks[domain] = site
    _save_playbooks(playbooks)
    LOGGER.info(
        "Recorded playbook for %s: %d login steps, %d nav paths",
        domain,
        len(login_actions),
        len(nav_actions),
    )


def get_playbook(domain: str) -> dict[str, Any] | None:
    if not domain:
        return None
    playbooks = _load_playbooks()
    return playbooks.get(domain)


def get_playbook_for_goal(goal: str) -> tuple[str, dict[str, Any] | None]:
    domain = _infer_target_domain(goal)
    if domain:
        pb = get_playbook(domain)
        if pb:
            return domain, pb
    return "", None


def _normalize_goal_key(goal: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", " ", (goal or "").strip().lower()).strip()


def record_native_macro(goal: str, app_name: str, history: list[dict[str, Any]]) -> bool:
    key = _normalize_goal_key(goal)
    if not key or not app_name or not history:
        return False

    steps: list[dict[str, Any]] = []
    for h in history[:_MAX_ACTIONS]:
        act = h.get("action", "")
        res = str(h.get("result", ""))
        if "Error" in res or act not in ("open_app", "click", "type_text", "key_combo"):
            continue
        entry: dict[str, Any] = {"action": act, "target": h.get("target", "")}
        if h.get("selector"):
            entry["selector"] = h["selector"]
        if h.get("text"):
            entry["text"] = h["text"]
        if "Locator: " in res:
            entry["locator"] = res.split("Locator: ", 1)[1].strip()
        steps.append(entry)

    if len(steps) < 2:
        return False

    playbooks = _load_playbooks()
    macros = playbooks.setdefault("native_macros", {})
    macros[key] = {
        "app_name": app_name,
        "steps": steps,
        "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_playbooks(playbooks)
    return True


def get_native_macro(goal: str) -> dict[str, Any] | None:
    key = _normalize_goal_key(goal)
    if not key:
        return None
    playbooks = _load_playbooks()
    return (playbooks.get("native_macros") or {}).get(key)
