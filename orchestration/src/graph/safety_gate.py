from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal

Decision = Literal["allow", "confirm", "deny"]
Reversibility = Literal["yes", "no", "unknown"]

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
class ApprovalRequest:
    id: str
    action: str
    action_kind: str
    target_app: str
    item: str
    reversible: Reversibility
    detail: str
    confirm_label: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "action": self.action,
            "action_kind": self.action_kind,
            "target_app": self.target_app,
            "item": self.item,
            "reversible": self.reversible,
            "detail": self.detail,
            "confirm_label": self.confirm_label,
        }


def make_approval_request(
    *,
    action: str,
    action_kind: str,
    target_app: str = "",
    item: str = "",
    reversible: Reversibility = "unknown",
    detail: str = "",
    confirm_label: str = "",
) -> ApprovalRequest:
    clean_action = (action or "Perform action").strip()[:80]
    return ApprovalRequest(
        id=uuid.uuid4().hex,
        action=clean_action,
        action_kind=(action_kind or "unknown").strip()[:32],
        target_app=(target_app or "").strip()[:80],
        item=(item or "").strip()[:240],
        reversible=reversible if reversible in ("yes", "no", "unknown") else "unknown",
        detail=(detail or clean_action).strip()[:400],
        confirm_label=(confirm_label or clean_action).strip()[:48],
    )


@dataclass(frozen=True)
class GateVerdict:
    decision: Decision
    reason: str = ""
    prompt: str = ""
    approval: ApprovalRequest | None = None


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
    app_norm = (target_app or "").strip().lower()
    app_display = (target_app or "").strip() or "unknown app"
    for close_combo in _CLOSE_COMBOS_MACOS:
        if close_combo == keys:
            action_name = "Quit app" if "q" in keys else "Close window or tab"
            detail = f"Pressing {combo} in {app_display}, which quits an app or closes a window/tab."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' quits an app or closes a window/tab.",
                prompt=f"LOKI wants to press {combo}, which closes a window or quits an app. Proceed? (yes/no)",
                approval=make_approval_request(
                    action=action_name,
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="unknown",
                    detail=detail,
                    confirm_label=action_name,
                ),
            )
    if not confirm_enabled:
        return GateVerdict("allow")

    layer = str((focused_element or {}).get("layer") or "").strip().lower()
    role = str((focused_element or {}).get("role") or "").strip()
    is_default = bool((focused_element or {}).get("is_default"))

    if keys in (frozenset({"cmd", "return"}), frozenset({"control", "return"})):
        if not app_norm or focused_element is None or _app_matches(app_norm, _SEND_SUBMIT_APPS) or layer in ("dialog", "sheet"):
            detail = f"Pressing {combo} in {app_display}, which may send or submit content."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may send or submit content in {app_display}.",
                prompt=f"LOKI wants to press {combo} in {app_display}, which may send or submit content. Proceed? (yes/no)",
                approval=make_approval_request(
                    action="Send or submit",
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="no" if _app_matches(app_norm, _MESSAGING_APPS) else "unknown",
                    detail=detail,
                    confirm_label="Send / Submit",
                ),
            )
        return GateVerdict("allow")

    if keys == frozenset({"cmd", "delete"}):
        if not app_norm or focused_element is None or _app_matches(app_norm, _DELETE_APPS) or layer in ("dialog", "sheet"):
            detail = f"Pressing {combo} in {app_display}, which may delete items or move them to Trash."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may delete items or move them to Trash in {app_display}.",
                prompt=f"LOKI wants to press {combo} in {app_display}, which may delete items. Proceed? (yes/no)",
                approval=make_approval_request(
                    action="Delete item",
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="no",
                    detail=detail,
                    confirm_label="Delete",
                ),
            )
        return GateVerdict("allow")

    if keys == frozenset({"return"}):
        if layer in ("dialog", "sheet"):
            detail = f"Pressing {combo} inside a {layer} in {app_display}."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may confirm a dialog or sheet in {app_display}.",
                prompt=f"LOKI wants to press {combo} inside a dialog in {app_display}. Proceed? (yes/no)",
                approval=make_approval_request(
                    action=f"Confirm {layer}",
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="unknown",
                    detail=detail,
                    confirm_label="Press Return",
                ),
            )
        if is_default:
            detail = f"Pressing {combo} triggers the default button in {app_display}."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' triggers the default button in {app_display}.",
                prompt=f"LOKI wants to press {combo} on the default button in {app_display}. Proceed? (yes/no)",
                approval=make_approval_request(
                    action="Trigger default button",
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="unknown",
                    detail=detail,
                    confirm_label="Press Return",
                ),
            )
        if not app_norm or not role:
            detail = f"Pressing {combo} in {app_display}, but the target element is unknown."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' has unknown app or focused element context.",
                prompt=f"LOKI wants to press {combo} in {app_display}, but the target element is unknown. Proceed? (yes/no)",
                approval=make_approval_request(
                    action="Press Return",
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="unknown",
                    detail=detail,
                    confirm_label="Press Return",
                ),
            )
        if _app_matches(app_norm, _MESSAGING_APPS):
            detail = f"Pressing {combo} in {app_display}, which may send a message."
            return GateVerdict(
                "confirm",
                reason=f"Shortcut '{combo}' may send a message in {app_display}.",
                prompt=f"LOKI wants to press {combo} in {app_display}, which may send a message. Proceed? (yes/no)",
                approval=make_approval_request(
                    action="Send message",
                    action_kind="key_combo",
                    target_app=target_app,
                    item=combo,
                    reversible="no",
                    detail=detail,
                    confirm_label="Send message",
                ),
            )
        if role in _NON_DESTRUCTIVE_RETURN_ROLES:
            return GateVerdict("allow")
        detail = f"Pressing {combo} on {role} in {app_display}."
        return GateVerdict(
            "confirm",
            reason=f"Shortcut '{combo}' in role '{role}' ({app_display}) may trigger an action.",
            prompt=f"LOKI wants to press {combo} on {role} in {app_display}. Proceed? (yes/no)",
            approval=make_approval_request(
                action="Press Return",
                action_kind="key_combo",
                target_app=target_app,
                item=role,
                reversible="unknown",
                detail=detail,
                confirm_label="Press Return",
            ),
        )

    return GateVerdict("allow")


def _check_typed_text(text: str, *, target_app: str = "", confirm_enabled: bool) -> GateVerdict:
    if not text:
        return GateVerdict("allow")
    if _DENY_SHELL_RE.search(text):
        return GateVerdict(
            "deny",
            reason="Typed text contains a blocked destructive shell command.",
        )
    if confirm_enabled and any(ch in _LINE_BREAKS for ch in text):
        preview = text.replace("\n", " ").replace("\r", " ")[:60]
        app_display = (target_app or "").strip() or "current app"
        return GateVerdict(
            "confirm",
            reason="Typed text contains a line break that may submit or send a message.",
            prompt=f'LOKI wants to type multi-line text ("{preview}..."). Proceed? (yes/no)',
            approval=make_approval_request(
                action="Type multi-line text",
                action_kind="type_text",
                target_app=target_app,
                item=preview,
                reversible="unknown",
                detail=f'Typing multi-line text in {app_display}: "{preview}"',
                confirm_label="Type text",
            ),
        )
    return GateVerdict("allow")


def _classify_click_reversibility(text: str) -> Reversibility:
    lowered = (text or "").lower()
    if any(
        k in lowered
        for k in (
            "send", "envoyer", "enviar", "senden", "发送", "送信",
            "delete", "supprimer", "eliminar", "borrar", "löschen", "loschen", "删除", "削除",
            "remove", "erase", "destroy", "wipe", "format", "permanently", "trash",
            "pay", "purchase", "buy now", "place order", "checkout", "transfer",
            "payer", "pagar", "bezahlen", "支付", "支払",
            "publish", "post", "publier", "publicar", "veröffentlichen", "发布", "公開",
            "merge", "fusionner", "合并", "force push", "deploy", "terminate", "revoke",
        )
    ):
        return "no"
    return "unknown"


def _check_click_target(
    label: str,
    snapshot: dict[str, Any] | None,
    *,
    target_app: str = "",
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
    app_display = (target_app or "").strip() or "current app"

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
                approval=make_approval_request(
                    action=f'Click "{target_name[:40]}"',
                    action_kind="click",
                    target_app=target_app,
                    item=dialog_text[:200] or target_name[:80],
                    reversible=_classify_click_reversibility(f"{target_name} {dialog_text}"),
                    detail=f'Clicking default button "{target_name[:60]}" in a {layer} in {app_display}.',
                    confirm_label=f"Click {target_name[:28]}",
                ),
            )
        if not combined_label:
            return GateVerdict(
                "confirm",
                reason=f"Target is an unlabelled element inside a {layer}.",
                prompt=f"LOKI wants to click an unlabelled element in a {layer}. Proceed? (yes/no)",
                approval=make_approval_request(
                    action="Click unlabelled button",
                    action_kind="click",
                    target_app=target_app,
                    item=dialog_text[:200] or f"Unlabelled element in {layer}",
                    reversible="unknown",
                    detail=f"Clicking an unlabelled element inside a {layer} in {app_display}.",
                    confirm_label="Click element",
                ),
            )
        if _GENERIC_DIALOG_AFFIRMATIVES_RE.match(_normalize_label(primary_label)):
            return GateVerdict(
                "confirm",
                reason=f"Target '{primary_label[:40]}' confirms a {layer}.",
                prompt=f'LOKI wants to click "{primary_label[:40]}" in a {layer}. Proceed? (yes/no)',
                approval=make_approval_request(
                    action=f'Confirm "{primary_label[:40]}"',
                    action_kind="click",
                    target_app=target_app,
                    item=dialog_text[:200] or primary_label[:80],
                    reversible=_classify_click_reversibility(f"{primary_label} {dialog_text}"),
                    detail=f'Clicking "{primary_label[:60]}" in a {layer} in {app_display}.',
                    confirm_label=primary_label[:32],
                ),
            )
        if (dialog_text and _RISKY_STEMS_RE.search(dialog_text)) or _RISKY_STEMS_RE.search(combined_label):
            target_name = primary_label or "button"
            detail_suffix = f': "{dialog_text[:80]}"' if dialog_text else ""
            return GateVerdict(
                "confirm",
                reason=f"Target '{target_name[:40]}' is inside a destructive {layer}{detail_suffix}.",
                prompt=f'LOKI wants to click "{target_name[:40]}" in {layer}{detail_suffix}. Proceed? (yes/no)',
                approval=make_approval_request(
                    action=f'Click "{target_name[:40]}"',
                    action_kind="click",
                    target_app=target_app,
                    item=dialog_text[:200] or target_name[:80],
                    reversible=_classify_click_reversibility(f"{combined_label} {dialog_text}"),
                    detail=f'Clicking "{target_name[:60]}" in {layer} in {app_display}{detail_suffix}.',
                    confirm_label=target_name[:32],
                ),
            )

    # 3. Unlabelled / unknown action target or missing snapshot on coordinate click.
    if is_coordinate_click and snapshot is None:
        return GateVerdict(
            "confirm",
            reason="Coordinate click has no element snapshot.",
            prompt="LOKI wants to click at screen coordinates without knowing the target element. Proceed? (yes/no)",
            approval=make_approval_request(
                action="Click unknown target",
                action_kind="click",
                target_app=target_app,
                item="Screen coordinates (element unknown)",
                reversible="unknown",
                detail=f"Clicking at screen coordinates in {app_display} without an element snapshot.",
                confirm_label="Click anyway",
            ),
        )
    if not combined_label and not identifier and role in _ACTION_ROLES:
        return GateVerdict(
            "confirm",
            reason=f"Unlabelled {role} has no label or identifier.",
            prompt=f"LOKI wants to click an unlabelled {role}. Proceed? (yes/no)",
            approval=make_approval_request(
                action="Click unlabelled button",
                action_kind="click",
                target_app=target_app,
                item=role,
                reversible="unknown",
                detail=f"Clicking an unlabelled {role} in {app_display}.",
                confirm_label="Click anyway",
            ),
        )

    # 4. Language-agnostic AX identifier check.
    if id_risky:
        target_name = primary_label or identifier
        return GateVerdict(
            "confirm",
            reason=f"Target identifier '{identifier[:60]}' indicates a risky action.",
            prompt=f'LOKI wants to click "{target_name[:60]}". Proceed? (yes/no)',
            approval=make_approval_request(
                action=target_name[:60],
                action_kind="click",
                target_app=target_app,
                item=identifier[:120],
                reversible=_classify_click_reversibility(f"{primary_label} {identifier}"),
                detail=f'Clicking "{target_name[:60]}" ({identifier[:60]}) in {app_display}.',
                confirm_label=target_name[:32],
            ),
        )

    # 5. Multilingual label & action stems.
    if combined_label and _RISKY_STEMS_RE.search(combined_label):
        target_name = primary_label or combined_label
        return GateVerdict(
            "confirm",
            reason=f"Target '{combined_label[:60]}' looks like an irreversible action.",
            prompt=f'LOKI wants to click "{combined_label[:60]}". Proceed? (yes/no)',
            approval=make_approval_request(
                action=target_name[:60],
                action_kind="click",
                target_app=target_app,
                item=target_name[:120],
                reversible=_classify_click_reversibility(combined_label),
                detail=f'Clicking "{target_name[:60]}" in {app_display}.',
                confirm_label=target_name[:32],
            ),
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
        return _check_typed_text(
            str(decision.get("text") or ""),
            target_app=target_app,
            confirm_enabled=use_confirm,
        )

    if action == "click":
        raw_selector = str(decision.get("selector") or decision.get("target") or "")
        is_index_selector = bool(re.fullmatch(r"\[?\d+\]?", raw_selector.strip()))
        target_label = resolved_label or ("" if (element_snapshot is not None or is_index_selector) else raw_selector)
        is_coord = "x" in decision and "y" in decision and not decision.get("selector")
        return _check_click_target(
            target_label,
            element_snapshot,
            target_app=target_app,
            is_coordinate_click=is_coord,
            confirm_enabled=use_confirm,
        )

    return GateVerdict("allow")
