from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Literal

Decision = Literal["allow", "confirm", "deny"]

# Chords that loginwindow handles globally on macOS even when posted to a single PID
# (lock screen, log out, Force Quit). Always denied.
_SESSION_COMBOS_MACOS: tuple[frozenset[str], ...] = (
    frozenset({"control", "cmd", "q"}),
    frozenset({"cmd", "shift", "q"}),
    frozenset({"cmd", "option", "shift", "q"}),
    frozenset({"cmd", "option", "escape"}),
    frozenset({"cmd", "option", "shift", "escape"}),
)

# Chords that quit an app or close a window/tab and can lose unsaved work.
_CLOSE_COMBOS_MACOS: tuple[frozenset[str], ...] = (
    frozenset({"cmd", "q"}),
    frozenset({"cmd", "w"}),
    frozenset({"cmd", "option", "w"}),
    frozenset({"cmd", "shift", "w"}),
)

_KEY_ALIASES: dict[str, str] = {
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "win": "cmd",
    "rightcmd": "cmd",
    "ctrl": "control",
    "rightcontrol": "control",
    "alt": "option",
    "opt": "option",
    "rightoption": "option",
    "rightshift": "shift",
    "esc": "escape",
    "enter": "return",
    "del": "delete",
}

_DENY_SHELL_RE = re.compile(
    r"(?:"
    r"rm\s+-[a-z]*r[a-z]*f"
    r"|rm\s+-[a-z]*f[a-z]*r"
    r"|\bsudo\b"
    r"|\bmkfs\b"
    r"|\bdd\s+if="
    r"|:\(\)\s*\{"
    r"|\bdiskutil\s+erase"
    r"|\bcsrutil\s+disable"
    r"|\b(?:curl|wget)\b[^\r\n]*?\|\s*(?:(?:ba|z|da|k|a|c|tc)?sh|fish|python[0-9.]*|perl|ruby|node|osascript)\b"
    r")",
    re.I,
)

_LINE_BREAKS = frozenset("\n\r\x03\x0b\x0c\x85\u2028\u2029")

_RISKY_STEMS_RE = re.compile(
    r"\b(?:"
    r"send|delete|remove|erase|trash|empty\s+trash|permanently|destroy|wipe|format"
    r"|pay|purchase|buy\s+now|place\s+order|checkout|confirm\s+payment|transfer"
    r"|submit|post|publish|unsubscribe|revoke|deactivate|reset\s+all"
    r")\b",
    re.I,
)

_BACKS_OUT_RE = re.compile(
    r"^\s*(?:cancel|dismiss|close|back|no|not\s+now|never\s*mind|keep|don'?t\s+(?:delete|send|remove))\s*$",
    re.I,
)

_AFFIRMATIVE_RE = re.compile(
    r"^\s*(?:y|yes|yeah|yep|yup|ok|okay|sure|confirm|confirmed|approve|approved|proceed|do\s+it|go\s+ahead|allow)\b",
    re.I,
)


@dataclass(frozen=True)
class GateVerdict:
    decision: Decision
    reason: str = ""
    prompt: str = ""


def confirmations_enabled() -> bool:
    return os.getenv("LOKI_SAFETY_CONFIRMATIONS", "1").strip().lower() not in ("0", "false", "no", "off")


def normalize_combo(combo: str) -> frozenset[str]:
    if not combo:
        return frozenset()
    parts = [p.strip().lower() for p in re.split(r"[+\s]+", combo) if p.strip()]
    normalized: set[str] = set()
    for part in parts:
        key = _KEY_ALIASES.get(part, part)
        if key in ("fn", "globe"):
            continue
        normalized.add(key)
    return frozenset(normalized)


def is_affirmative(answer: str) -> bool:
    if not answer:
        return False
    return bool(_AFFIRMATIVE_RE.match(answer.strip()))


def _check_key_combo(combo: str) -> GateVerdict:
    keys = normalize_combo(combo)
    if not keys:
        return GateVerdict("allow")
    for blocked in _SESSION_COMBOS_MACOS:
        if blocked <= keys:
            return GateVerdict(
                "deny",
                reason=f"System session shortcut '{combo}' is blocked (lock/logout/Force Quit).",
            )
    for close_combo in _CLOSE_COMBOS_MACOS:
        if close_combo == keys:
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' quits an app or closes a window/tab.",
                prompt=f"LOKI wants to press {combo}, which closes a window or quits an app. Proceed? (yes/no)",
            )
    return GateVerdict("allow")


def _check_typed_text(text: str, *, confirm_enabled: bool) -> GateVerdict:
    if not text:
        return GateVerdict("allow")
    if _DENY_SHELL_RE.search(text):
        return GateVerdict(
            "deny",
            reason="Typed text contains a blocked destructive shell command.",
        )
    if confirm_enabled and any(ch in _LINE_BREAKS for ch in text):
        preview = text.replace("\n", " ").replace("\r", " ")[:60]
        return GateVerdict(
            "confirm",
            reason="Typed text contains a line break that may submit or send a message.",
            prompt=f'LOKI wants to type multi-line text ("{preview}..."). Proceed? (yes/no)',
        )
    return GateVerdict("allow")


def _check_click_target(
    label: str,
    snapshot: dict[str, Any] | None,
    *,
    confirm_enabled: bool,
) -> GateVerdict:
    if not confirm_enabled:
        return GateVerdict("allow")

    clean_label = (label or "").strip()
    if _BACKS_OUT_RE.match(clean_label):
        return GateVerdict("allow")

    snap_label = str((snapshot or {}).get("label") or "").strip()
    if snap_label and _BACKS_OUT_RE.match(snap_label):
        return GateVerdict("allow")

    combined_label = " ".join(p for p in (clean_label, snap_label) if p).strip()
    if combined_label and _RISKY_STEMS_RE.search(combined_label):
        return GateVerdict(
            "confirm",
            reason=f"Target '{combined_label[:60]}' looks like an irreversible action.",
            prompt=f'LOKI wants to click "{combined_label[:60]}". Proceed? (yes/no)',
        )

    dialog_text = str((snapshot or {}).get("dialog_text") or "").strip()
    layer = str((snapshot or {}).get("layer") or "").strip().lower()
    if layer in ("dialog", "sheet") and dialog_text and _RISKY_STEMS_RE.search(dialog_text):
        target_name = combined_label or "button"
        return GateVerdict(
            "confirm",
            reason=f"Target '{target_name[:40]}' is inside a destructive dialog: '{dialog_text[:80]}'.",
            prompt=f'LOKI wants to click "{target_name[:40]}" in dialog "{dialog_text[:80]}". Proceed? (yes/no)',
        )

    return GateVerdict("allow")


def evaluate_action(
    action: str,
    decision: dict[str, Any],
    *,
    resolved_label: str = "",
    element_snapshot: dict[str, Any] | None = None,
    confirm_enabled: bool | None = None,
) -> GateVerdict:
    """Evaluate a graph UI action deterministically before execution.

    Order of checks:
    1. Hard deny (system session chords, destructive shell commands) — never bypassed.
    2. Close/quit chords (Cmd+Q / Cmd+W) — always ask even if confirmations are off.
    3. Multi-line typing and risky click targets / destructive dialogs — ask when confirmations are on.
    """
    use_confirm = confirmations_enabled() if confirm_enabled is None else confirm_enabled

    if action == "key_combo":
        return _check_key_combo(str(decision.get("combo") or ""))

    if action == "type_text":
        return _check_typed_text(str(decision.get("text") or ""), confirm_enabled=use_confirm)

    if action == "click":
        target_label = resolved_label or str(decision.get("selector") or decision.get("target") or "")
        return _check_click_target(target_label, element_snapshot, confirm_enabled=use_confirm)

    return GateVerdict("allow")
