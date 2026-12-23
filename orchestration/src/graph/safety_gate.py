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
    "backspace": "delete",
    "forwarddelete": "delete",
}

_SEND_SUBMIT_APPS: frozenset[str] = frozenset(
    {
        "mail",
        "messages",
        "slack",
        "discord",
        "teams",
        "microsoft teams",
        "outlook",
        "gmail",
        "telegram",
        "whatsapp",
        "signal",
        "spark",
        "airmail",
        "mimestream",
        "superhuman",
        "safari",
        "chrome",
        "google chrome",
        "arc",
        "firefox",
        "brave",
        "edge",
        "microsoft edge",
        "notes",
        "pages",
        "word",
        "notion",
        "obsidian",
        "textedit",
        "code",
        "visual studio code",
        "cursor",
        "xcode",
        "terminal",
        "iterm",
        "iterm2",
        "warp",
        "alacritty",
        "kitty",
    }
)

_DELETE_APPS: frozenset[str] = frozenset(
    {
        "finder",
        "mail",
        "notes",
        "photos",
        "reminders",
        "messages",
        "slack",
        "discord",
        "outlook",
        "spark",
        "airmail",
        "calendar",
        "contacts",
        "safari",
        "chrome",
        "google chrome",
        "arc",
        "firefox",
        "brave",
    }
)

_MESSAGING_APPS: frozenset[str] = frozenset(
    {
        "mail",
        "messages",
        "slack",
        "discord",
        "teams",
        "microsoft teams",
        "outlook",
        "gmail",
        "telegram",
        "whatsapp",
        "signal",
        "spark",
        "airmail",
        "mimestream",
        "superhuman",
        "twitter",
        "x",
        "linkedin",
    }
)

_NON_DESTRUCTIVE_RETURN_ROLES: frozenset[str] = frozenset(
    {
        "AXTextField",
        "AXComboBox",
        "AXSearchField",
    }
)

_ACTION_ROLES: frozenset[str] = frozenset(
    {
        "AXButton",
        "AXMenuItem",
        "AXLink",
        "AXToolbarButton",
    }
)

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
    r"(?:"
    r"\b(?:"
    # EN
    r"send|delete|remove|erase|trash|empty\s+trash|permanently|destroy|wipe|format"
    r"|pay|purchase|buy\s+now|place\s+order|checkout|confirm\s+payment|transfer"
    r"|submit|post|publish|unsubscribe|revoke|deactivate|reset\s+all"
    r"|merge|merge\s+pull\s+request|force\s+push|discard|deploy|terminate|archive"
    # FR
    r"|envoyer|supprimer|effacer|publier|payer|fusionner"
    # ES
    r"|enviar|eliminar|borrar|publicar|pagar"
    # DE
    r"|senden|l[oö]schen|entfernen|bezahlen|ver[oö]ffentlichen"
    r")\b"
    # ZH / JA (no ASCII word boundaries)
    r"|发送|删除|移除|合并|发布|支付|送信|削除|公開|支払"
    r")",
    re.I,
)

_RISKY_ID_STEMS: frozenset[str] = frozenset(
    {
        "send",
        "submit",
        "delete",
        "trash",
        "remove",
        "erase",
        "destroy",
        "merge",
        "publish",
        "post",
        "pay",
        "purchase",
        "checkout",
        "transfer",
        "revoke",
        "unsubscribe",
        "deactivate",
        "discard",
        "deploy",
        "force",
        "reset",
        "destructive",
        "nsalertfirstbutton",
    }
)

_GENERIC_DIALOG_AFFIRMATIVES_RE = re.compile(
    r"\A(?:ok|okay|yes|continue|confirm|done|oui|s[ií]|ja|确定|好|はい)[.!]?\Z",
    re.I,
)

_BACKS_OUT_EXACT: frozenset[str] = frozenset(
    {
        "cancel",
        "annuler",
        "cancelar",
        "abbrechen",
        "取消",
        "キャンセル",
        "don't save",
        "dont save",
        "don't delete",
        "dont delete",
        "don't send",
        "dont send",
        "keep",
        "dismiss",
        "not now",
        "never mind",
        "nevermind",
        "back",
    }
)

_AFFIRMATIVE_RE = re.compile(
    r"\A(?:y|yes|yeah|yep|yup|ok|okay|sure|confirm|confirmed|approve|approved|proceed|allow|go\s+ahead|do\s+it)[.!]?\Z",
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


def _tokenize_identifier(identifier: str) -> set[str]:
    if not identifier:
        return set()
    raw = identifier.strip()
    tokens: set[str] = {raw.lower()}
    # Split camelCase / PascalCase, then split on non-alphanumeric separators.
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    for part in re.split(r"[^a-zA-Z0-9]+", spaced):
        if part:
            tokens.add(part.lower())
    return tokens


def _identifier_is_risky(identifier: str) -> bool:
    if not identifier:
        return False
    lowered = identifier.lower()
    if "nsalertfirstbutton" in lowered:
        return True
    return bool(_tokenize_identifier(identifier) & _RISKY_ID_STEMS)


def _normalize_label(label: str) -> str:
    return re.sub(r"\s+", " ", (label or "").strip().lower()).replace("\u2019", "'")


def _app_matches(app_norm: str, apps: frozenset[str]) -> bool:
    if not app_norm:
        return False
    return app_norm in apps or any(a == app_norm or app_norm.endswith(f".{a}") for a in apps)


def _check_key_combo(
    combo: str,
    *,
    target_app: str = "",
    focused_element: dict[str, Any] | None = None,
    confirm_enabled: bool = True,
) -> GateVerdict:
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
    if not confirm_enabled:
        return GateVerdict("allow")

    app_norm = (target_app or "").strip().lower()
    app_display = (target_app or "").strip() or "unknown app"
    layer = str((focused_element or {}).get("layer") or "").strip().lower()
    role = str((focused_element or {}).get("role") or "").strip()
    is_default = bool((focused_element or {}).get("is_default"))

    if keys in (frozenset({"cmd", "return"}), frozenset({"control", "return"})):
        if not app_norm or focused_element is None or _app_matches(app_norm, _SEND_SUBMIT_APPS) or layer in ("dialog", "sheet"):
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may send or submit content in {app_display}.",
                prompt=f"LOKI wants to press {combo} in {app_display}, which may send or submit content. Proceed? (yes/no)",
            )
        return GateVerdict("allow")

    if keys == frozenset({"cmd", "delete"}):
        if not app_norm or focused_element is None or _app_matches(app_norm, _DELETE_APPS) or layer in ("dialog", "sheet"):
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may delete items or move them to Trash in {app_display}.",
                prompt=f"LOKI wants to press {combo} in {app_display}, which may delete items. Proceed? (yes/no)",
            )
        return GateVerdict("allow")

    if keys == frozenset({"return"}):
        if layer in ("dialog", "sheet"):
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may confirm a dialog or sheet in {app_display}.",
                prompt=f"LOKI wants to press {combo} inside a dialog in {app_display}. Proceed? (yes/no)",
            )
        if is_default:
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' triggers the default button in {app_display}.",
                prompt=f"LOKI wants to press {combo} on the default button in {app_display}. Proceed? (yes/no)",
            )
        if not app_norm or not role:
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' has unknown app or focused element context.",
                prompt=f"LOKI wants to press {combo} in {app_display}, but the target element is unknown. Proceed? (yes/no)",
            )
        if _app_matches(app_norm, _MESSAGING_APPS):
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may send a message in {app_display}.",
                prompt=f"LOKI wants to press {combo} in {app_display}, which may send a message. Proceed? (yes/no)",
            )
        if role in _NON_DESTRUCTIVE_RETURN_ROLES:
            return GateVerdict("allow")
        return GateVerdict(
            "confirm",
            reason=f"Shortcut '{combo}' in role '{role}' ({app_display}) may trigger an action.",
            prompt=f"LOKI wants to press {combo} on {role} in {app_display}. Proceed? (yes/no)",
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
    is_coordinate_click: bool = False,
    confirm_enabled: bool,
) -> GateVerdict:
    if not confirm_enabled:
        return GateVerdict("allow")

    snap = snapshot or {}
    clean_label = (label or "").strip()
    snap_label = str(snap.get("label") or "").strip()
    identifier = str(snap.get("identifier") or "").strip()
    role = str(snap.get("role") or "").strip()
    layer = str(snap.get("layer") or "").strip().lower()
    dialog_text = str(snap.get("dialog_text") or "").strip()
    is_default = bool(snap.get("is_default"))

    norm_clean = _normalize_label(clean_label)
    norm_snap = _normalize_label(snap_label)
    id_risky = _identifier_is_risky(identifier)

    # 1. Explicit back-out allowlist (only when identifier is not destructive).
    if not id_risky and (norm_clean in _BACKS_OUT_EXACT or norm_snap in _BACKS_OUT_EXACT):
        return GateVerdict("allow")

    combined_label = " ".join(p for p in (clean_label, snap_label) if p).strip()
    primary_label = snap_label or clean_label

    # 2. Dialog / Sheet context.
    if layer in ("dialog", "sheet"):
        if is_default:
            target_name = primary_label or "default button"
            return GateVerdict(
                "confirm",
                reason=f"Target '{target_name[:40]}' is the default button in a {layer}.",
                prompt=f'LOKI wants to click default button "{target_name[:40]}" in a {layer}. Proceed? (yes/no)',
            )
        if not combined_label:
            return GateVerdict(
                "confirm",
                reason=f"Target is an unlabelled element inside a {layer}.",
                prompt=f"LOKI wants to click an unlabelled element in a {layer}. Proceed? (yes/no)",
            )
        if _GENERIC_DIALOG_AFFIRMATIVES_RE.match(_normalize_label(primary_label)):
            return GateVerdict(
                "confirm",
                reason=f"Target '{primary_label[:40]}' confirms a {layer}.",
                prompt=f'LOKI wants to click "{primary_label[:40]}" in a {layer}. Proceed? (yes/no)',
            )
        if (dialog_text and _RISKY_STEMS_RE.search(dialog_text)) or _RISKY_STEMS_RE.search(combined_label):
            target_name = primary_label or "button"
            detail = f': "{dialog_text[:80]}"' if dialog_text else ""
            return GateVerdict(
                "confirm",
                reason=f"Target '{target_name[:40]}' is inside a destructive {layer}{detail}.",
                prompt=f'LOKI wants to click "{target_name[:40]}" in {layer}{detail}. Proceed? (yes/no)',
            )

    # 3. Unlabelled / unknown action target or missing snapshot on coordinate click.
    if is_coordinate_click and snapshot is None:
        return GateVerdict(
            "confirm",
            reason="Coordinate click has no element snapshot.",
            prompt="LOKI wants to click at screen coordinates without knowing the target element. Proceed? (yes/no)",
        )
    if not combined_label and not identifier and role in _ACTION_ROLES:
        return GateVerdict(
            "confirm",
            reason=f"Unlabelled {role} has no label or identifier.",
            prompt=f"LOKI wants to click an unlabelled {role}. Proceed? (yes/no)",
        )

    # 4. Language-agnostic AX identifier check.
    if id_risky:
        target_name = primary_label or identifier
        return GateVerdict(
            "confirm",
            reason=f"Target identifier '{identifier[:60]}' indicates a risky action.",
            prompt=f'LOKI wants to click "{target_name[:60]}". Proceed? (yes/no)',
        )

    # 5. Multilingual label & action stems.
    if combined_label and _RISKY_STEMS_RE.search(combined_label):
        return GateVerdict(
            "confirm",
            reason=f"Target '{combined_label[:60]}' looks like an irreversible action.",
            prompt=f'LOKI wants to click "{combined_label[:60]}". Proceed? (yes/no)',
        )

    # 6. Fallback: known benign role + non-empty non-risky label + outside dialog/sheet.
    return GateVerdict("allow")


def evaluate_action(
    action: str,
    decision: dict[str, Any],
    *,
    resolved_label: str = "",
    element_snapshot: dict[str, Any] | None = None,
    target_app: str = "",
    focused_element: dict[str, Any] | None = None,
    confirm_enabled: bool | None = None,
) -> GateVerdict:
    # Close/quit chords are always confirmed, even when confirmations are off.
    use_confirm = confirmations_enabled() if confirm_enabled is None else confirm_enabled

    if action == "key_combo":
        return _check_key_combo(
            str(decision.get("combo") or ""),
            target_app=target_app,
            focused_element=focused_element,
            confirm_enabled=use_confirm,
        )

    if action == "type_text":
        return _check_typed_text(str(decision.get("text") or ""), confirm_enabled=use_confirm)

    if action == "click":
        raw_selector = str(decision.get("selector") or decision.get("target") or "")
        is_index_selector = bool(re.fullmatch(r"\[?\d+\]?", raw_selector.strip()))
        target_label = resolved_label or ("" if (element_snapshot is not None or is_index_selector) else raw_selector)
        is_coord = "x" in decision and "y" in decision and not decision.get("selector")
        return _check_click_target(
            target_label,
            element_snapshot,
            is_coordinate_click=is_coord,
            confirm_enabled=use_confirm,
        )

    return GateVerdict("allow")
