from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable

from src.graph.config import Action
from src.runtime_policy import strict_offline
from src.tools.utils import mac_bridge
from src.tools.utils.cgevent_poster import execution_mode, get_poster

_COMMANDS: dict[str, Action] = {
    "open calculator": {"action": "open_app", "name": "Calculator"},
    "scroll up": {"action": "scroll", "direction": "up"},
    "scroll down": {"action": "scroll", "direction": "down"},
    "next tab": {"action": "key_combo", "combo": "control+tab"},
    "previous tab": {"action": "key_combo", "combo": "control+shift+tab"},
}
_BROWSER_IDS = frozenset({"com.apple.Safari", "com.google.Chrome"})
_CALCULATOR_PATH = "/System/Applications/Calculator.app"


class InstantActionError(RuntimeError):
    pass


def match_instant_command(goal: str) -> Action | None:
    if strict_offline() or os.getenv("LOKI_INSTANT_COMMANDS", "1").strip() == "0":
        return None
    # Accept a transcript's final period, but never collapse line breaks or strip a question mark.
    if len(goal) > 64 or not goal.isascii() or any(not ch.isprintable() and ch != "\t" for ch in goal):
        return None
    match = _COMMANDS.get(" ".join(goal.lower().split()).removesuffix("."))
    return match.copy() if match is not None else None


def _open_calculator() -> None:
    if sys.platform != "darwin":
        raise InstantActionError("Opening Calculator requires macOS.")
    cmd = ["/usr/bin/open"]
    if execution_mode() == "background":
        cmd.append("-g")
    try:
        subprocess.run([*cmd, _CALCULATOR_PATH], capture_output=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        raise InstantActionError("Could not open the built-in Calculator.") from None


def _focused_browser_pid() -> int | None:
    if sys.platform != "darwin":
        return None
    ok, result = mac_bridge.try_call(
        "ax.focused_browser_pid",
        {"bundle_ids": sorted(_BROWSER_IDS)},
        timeout=2.0,
    )
    if ok and isinstance(result, dict):
        pid = result.get("pid")
        return int(pid) if pid is not None else None
    try:
        from AppKit import NSWorkspace
        from ApplicationServices import (
            AXIsProcessTrusted,
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementSetMessagingTimeout,
            kAXFocusedWindowAttribute,
        )

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None or app.bundleIdentifier() not in _BROWSER_IDS or not AXIsProcessTrusted():
            return None
        pid = int(app.processIdentifier())
        if pid > 0:
            element = AXUIElementCreateApplication(pid)
            if AXUIElementSetMessagingTimeout(element, 0.2) != 0:
                return None
            err, window = AXUIElementCopyAttributeValue(element, kAXFocusedWindowAttribute, None)
            if err == 0 and window is not None and app.isActive():
                return pid
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    return None


_BROWSER_APP_NAMES = frozenset({"safari", "google chrome", "chrome", "arc", "brave", "firefox", "microsoft edge", "edge"})


def _session_browser_pid() -> int | None:
    try:
        from src.memory import SessionMemory
        from src.tools.utils.ax_locator import find_app_pid

        app_name = SessionMemory().get_fresh_context().get("current_app", "").strip()
        if not app_name or app_name.lower() not in _BROWSER_APP_NAMES:
            return None
        pid = find_app_pid(app_name)
        return int(pid) if pid is not None and pid > 0 else None
    except Exception:
        return None


def execute_instant_action(decision: Action, *, cancelled: Callable[[], bool] | None = None) -> str:
    # Only call after the graph's cancellation and SafetyGate checks.
    if decision == _COMMANDS["open calculator"]:
        _open_calculator()
        return "Opened Calculator."

    if decision not in _COMMANDS.values():
        raise InstantActionError("Unsupported instant command.")

    pid = _focused_browser_pid()
    if pid is None and decision["action"] == "scroll":
        pid = _session_browser_pid()
    if cancelled is not None and cancelled():
        raise InstantActionError("Cancelled by user.")
    if pid is None:
        raise InstantActionError("Put an open Safari or Chrome window in front and grant Loki Accessibility. If Loki has keyboard focus, try the voice shortcut.")

    # Unlike the planner's general tools, these commands must never fall back to global input.
    poster = get_poster()
    if decision["action"] == "scroll":
        direction = decision["direction"]
        posted = poster.scroll(3 if direction == "up" else -3, target_pid=pid, mode="background")
        message = f"Sent a scroll {direction} to the browser."
    else:
        combo = decision["combo"]
        posted = poster.key_combo(combo, target_pid=pid, mode="background")
        direction = "next" if combo == "control+tab" else "previous"
        message = f"Sent the {direction}-tab shortcut to the browser."

    if not posted.ok:
        raise InstantActionError("Could not send the command to the focused browser.")
    return message
