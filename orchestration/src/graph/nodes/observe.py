from __future__ import annotations

import logging
import os
import time
from typing import Any

from src.graph.config import LokiState
from src.runtime_policy import strict_offline
from src.tools.utils.ax_locator import activate_app, build_locator_tree, find_app_pid, get_all_locators
from src.tools.utils.cgevent_poster import execution_mode
from src.tools.utils.safari import read_safari_front_page
from src.tools.utils.chromium_cdp import get_cdp_ax_elements, get_osascript_elements, get_chromium_app_info
from src.tools.utils.constants import SCREENSHOTS_DIR
from src.tools.utils.ocr import latest_screenshot, run_ocr
from src.tools.utils.window_capture import capture_focused_window, get_latest_frame_b64

LOGGER = logging.getLogger(__name__)
OCR_FALLBACK_ENABLED = os.getenv("LOKI_OCR_FALLBACK", "0") in ("1", "true", "True")
VISION_FALLBACK_ENABLED = os.getenv("LOKI_VISION_FALLBACK", "0") in ("1", "true", "True")

_MIN_NATIVE_ELEMENTS = 8
_PAGE_TEXT_LINES = 30
_WEB_LABEL_LIMIT = 50
_GENERAL_LABEL_LIMIT = 40
_IGNORED_LABEL_MAX_CHARS = 3
_OCR_MAX_LINES = 40
_OCR_TEXT_CHARS = 60
_NATIVE_ELEMENT_LIMIT = 60
_NATIVE_TEXT_CHARS = 60
_LOCATOR_ELEMENT_LIMIT = 80
_SIDEBAR_ELEMENT_CAP = 6
_SIDEBAR_X_THRESHOLD = 200
_LABEL_CHARS = 50
_TREE_LINE_LIMIT = 25
_TREE_LABEL_CHARS = 40
_LOG_URL_CHARS = 60
_LOG_TITLE_CHARS = 40


def observe_node(state: LokiState) -> dict[str, Any]:
    cancel_ev = state.get("cancel_event")
    if cancel_ev is not None and cancel_ev.is_set():
        return {"done": True, "error": "Cancelled by user", "result": "Cancelled by user."}

    if strict_offline():
        elements, _, text, _, _, _, _ = _try_ax_locator_tier(None)
        return {"screen_elements": elements, "page_text": text, "current_url": "", "screenshot_b64": ""}

    history = state.get("history", [])
    if history:
        last_action = history[-1].get("action", "")
        last_result = str(history[-1].get("result", "")).lower()
        if last_action in {"wait", "scroll"} or (
            last_action == "type_text" and "pressed return" not in last_result
        ):
            LOGGER.info("observe: skipping re-scan after trivial action '%s'", last_action)
            return {}
        if last_action in {"open_app", "key_combo"} or "pressed return" in last_result:
            LOGGER.info("observe: forcing fresh scan after '%s'", last_action)

    cur_url = ""
    page_title = ""
    target_app = state.get("_opened_app_name", "")
    elements_str, ax_tree, page_text, locator_map, coords_map, snapshots_map = _observe_native(
        target_app=target_app
    )

    if target_app.lower() == "safari":
        safari_url, safari_title, safari_text = read_safari_front_page()
        if safari_url:
            cur_url = safari_url
        if safari_title and not page_title:
            page_title = safari_title
        if safari_text:
            page_text = f"{safari_text}\n{page_text}".strip() if page_text else safari_text

    # Preserve richer page_text fetched by an explicit read_page on the immediately preceding step.
    history = state.get("history") or []
    prev_action = history[-1].get("action") if history else None
    existing_text = str(state.get("page_text") or "")
    if prev_action == "read_page" and len(existing_text) > len(page_text):
        page_text = existing_text
        if not page_title and state.get("page_title"):
            page_title = str(state["page_title"])

    LOGGER.info(
        "observe: url=%s title=%s text=%d chars, ax_tree=%d chars, %d element lines",
        cur_url[:_LOG_URL_CHARS] if cur_url else "(none)",
        page_title[:_LOG_TITLE_CHARS] if page_title else "(none)",
        len(page_text),
        len(ax_tree),
        elements_str.count("\n") + 1 if elements_str else 0,
    )

    updates: dict[str, Any] = {
        "current_url": cur_url,
        "page_title": page_title,
        "page_text": page_text,
        "screen_elements": elements_str,
    }
    if locator_map:
        updates["_locator_map"] = locator_map
        cur_loc_set = {str(v) for k, v in locator_map.items() if k.isdigit() and len(k) <= 2}
        prev_locs = state.get("_prev_locators") or []
        if prev_locs:
            prev_set = set(prev_locs)
            added = len(cur_loc_set - prev_set)
            removed = len(prev_set - cur_loc_set)
            if added == 0 and removed == 0:
                updates["ui_delta_summary"] = "0 structural UI changes since last action"
            else:
                updates["ui_delta_summary"] = f"+{added} new UI element(s), -{removed} removed"
        updates["_prev_locators"] = sorted(cur_loc_set)
    if coords_map:
        updates["_element_coords_map"] = coords_map
    if snapshots_map:
        updates["_element_snapshots"] = snapshots_map

    if VISION_FALLBACK_ENABLED:
        no_ui_delta = updates.get("ui_delta_summary", "").startswith("0 structural")
        sparse_ax = len(locator_map) < _MIN_NATIVE_ELEMENTS
        if sparse_ax or no_ui_delta:
            frame_b64 = get_latest_frame_b64(max_age_s=5.0)
            if frame_b64:
                updates["screenshot_b64"] = frame_b64
    return updates


def _activate_and_get_pid(target_app: str) -> int | None:
    if not target_app:
        return None
    if execution_mode() == "background":
        pid = find_app_pid(target_app)
        if pid is not None:
            LOGGER.info("observe: targeting app '%s' in background (PID %d)", target_app, pid)
        return pid
    pid = activate_app(target_app, wait_timeout=1.0)
    if pid is not None:
        LOGGER.info("observe: targeting app '%s' (PID %d)", target_app, pid)
    return pid


def _try_cdp_tier(app_info: dict[str, Any] | None) -> tuple[str, str] | None:
    if not app_info or not app_info.get("cdp_port"):
        return None
    try:
        cdp_elements = get_cdp_ax_elements(app_info["cdp_port"])
        if len(cdp_elements) >= _MIN_NATIVE_ELEMENTS:
            elements_str = _format_native_elements(cdp_elements)
            page_text = "\n".join(e["text"] for e in cdp_elements[:_PAGE_TEXT_LINES])
            LOGGER.info("observe: CDP tier accepted (%d elements)", len(cdp_elements))
            return elements_str, page_text
    except Exception as exc:
        LOGGER.debug("observe: Chromium detection failed: %s", exc)
    return None


def _try_osascript_tier(app_info: dict[str, Any] | None) -> tuple[str, str] | None:
    if not app_info:
        return None
    try:
        osa_elements = get_osascript_elements(app_info["name"])
        if len(osa_elements) >= _MIN_NATIVE_ELEMENTS:
            elements_str = _format_native_elements(osa_elements)
            page_text = "\n".join(e["text"] for e in osa_elements[:_PAGE_TEXT_LINES])
            LOGGER.info("observe: osascript tier accepted (%d elements)", len(osa_elements))
            return elements_str, page_text
    except Exception as exc:
        LOGGER.debug("observe: osascript tier failed: %s", exc)
    return None


def _try_ax_locator_tier(
    target_pid: int | None,
) -> tuple[str, str, str, dict[str, Any], dict[str, Any], dict[str, Any], bool]:
    try:
        tree = build_locator_tree(pid=target_pid)
        if not tree:
            return "", "", "", {}, {}, {}, False

        all_locators = get_all_locators(tree)
        if not all_locators:
            return "", "", "", {}, {}, {}, False

        elements_str, locator_map, coords_map, snapshots_map = _format_locator_elements(all_locators)
        ax_tree = _format_locator_tree(all_locators)
        web_labels = [
            e["label"]
            for e in all_locators
            if e.get("label")
            and len(str(e["label"]).strip()) > _IGNORED_LABEL_MAX_CHARS
            and "AXWebArea" in str(e.get("locator", ""))
        ]
        general_labels = [
            e["label"]
            for e in all_locators
            if e.get("label")
            and len(str(e["label"]).strip()) > _IGNORED_LABEL_MAX_CHARS
            and e.get("role", "") not in ("AXMenuBarItem", "AXMenuBar", "AXMenuItem")
        ]
        chosen_labels = web_labels[:_WEB_LABEL_LIMIT] if web_labels else general_labels[:_GENERAL_LABEL_LIMIT]
        page_text = "\n".join(chosen_labels)

        interactable_content = [
            e for e in all_locators
            if e.get("interactable") and e.get("role", "") not in ("AXMenuBarItem", "AXMenuBar", "AXMenuItem")
        ]
        is_sufficient = len(interactable_content) >= _MIN_NATIVE_ELEMENTS
        return elements_str, ax_tree, page_text, locator_map, coords_map, snapshots_map, is_sufficient
    except Exception as exc:
        LOGGER.debug("observe: AX locator tier failed: %s", exc)
        return "", "", "", {}, {}, {}, False


def _append_ocr_fallback(
    elements_str: str,
    locator_map: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    loc_map = dict(locator_map) if locator_map else {}
    interactable_lines = [
        line for line in (elements_str or "").split("\n") if line.strip() and "[static]" not in line
    ]
    if elements_str and len(interactable_lines) >= _MIN_NATIVE_ELEMENTS:
        return elements_str, loc_map

    try:
        out_path = SCREENSHOTS_DIR / f"observe_{int(time.time())}.png"
        capture_focused_window(out_path)
        img_path = out_path if out_path.exists() else latest_screenshot()
        if not img_path:
            return elements_str, loc_map

        existing_lines = [ln for ln in (elements_str or "").split("\n") if ln.strip()]
        start_idx = len(existing_lines)

        ocr_lines_raw = run_ocr(img_path)
        if ocr_lines_raw:
            ocr_lines = [
                f"[{start_idx + i:02d}] [static] <ocr> {text[:_OCR_TEXT_CHARS]}"
                for i, text in enumerate(ocr_lines_raw[:_OCR_MAX_LINES])
                if text.strip()
            ]
            if ocr_lines:
                LOGGER.info("observe: OCR supplemented %d text elements", len(ocr_lines))
                combined = (elements_str + "\n" if elements_str else "") + "\n".join(ocr_lines)
                return combined, loc_map
    except Exception as exc:
        LOGGER.debug("observe: OCR fallback failed: %s", exc)

    return elements_str, loc_map


def _observe_native(
    target_app: str = "",
) -> tuple[str, str, str, dict[str, Any], dict[str, Any], dict[str, Any]]:
    target_pid = _activate_and_get_pid(target_app)

    elements_str, ax_tree, page_text, locator_map, coords_map, snapshots_map, is_sufficient = (
        _try_ax_locator_tier(target_pid)
    )
    if is_sufficient:
        return elements_str, ax_tree, page_text, locator_map, coords_map, snapshots_map

    app_info: dict[str, Any] | None = None
    try:
        app_info = get_chromium_app_info()
    except Exception:
        pass

    cdp_res = _try_cdp_tier(app_info)
    if cdp_res:
        return cdp_res[0], "", cdp_res[1], {}, {}, {}

    osa_res = _try_osascript_tier(app_info)
    if osa_res:
        return osa_res[0], "", osa_res[1], {}, {}, {}

    if OCR_FALLBACK_ENABLED:
        elements_str, locator_map = _append_ocr_fallback(elements_str, locator_map)
    return elements_str, ax_tree, page_text, locator_map, coords_map, snapshots_map


def _format_native_elements(elements: list[dict[str, Any]]) -> str:
    lines = []
    for i, e in enumerate(elements[:_NATIVE_ELEMENT_LIMIT]):
        role = e.get("role_desc") or e.get("role", "").removeprefix("AX").lower() or "element"
        text = e.get("text", "")[:_NATIVE_TEXT_CHARS]
        marker = "" if e.get("interactable", True) else " [static]"
        lines.append(f"[{i:02d}]{marker} <{role}> {text}")
    return "\n".join(lines)


def _format_locator_elements(
    locators: list[dict[str, Any]],
) -> tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]:
    max_elements = _LOCATOR_ELEMENT_LIMIT
    sidebar_cap = _SIDEBAR_ELEMENT_CAP
    sidebar_x_threshold = _SIDEBAR_X_THRESHOLD

    def is_sidebar(e: dict[str, Any]) -> bool:
        loc = e.get("locator", "").lower()
        return "sidebar" in loc or "outline" in loc or e.get("center_x", 500) < sidebar_x_threshold

    def is_web_content(e: dict[str, Any]) -> bool:
        return "AXWebArea" in str(e.get("locator", ""))

    def is_transient(e: dict[str, Any]) -> bool:
        return bool(e.get("layer"))

    # Controls inside an open menu, popover, sheet, or dialog sit on top and are listed first
    # so caps never drop them for background controls.
    transient_inter = [e for e in locators if e.get("interactable") and is_transient(e)]
    sidebar_inter = [
        e for e in locators
        if e.get("interactable") and not is_transient(e) and is_sidebar(e) and not is_web_content(e)
    ]
    web_inter = [
        e for e in locators
        if e.get("interactable") and not is_transient(e) and is_web_content(e) and e.get("label")
    ]
    content_inter = [
        e for e in locators
        if e.get("interactable") and not is_transient(e) and not is_sidebar(e) and not is_web_content(e)
    ]
    static = [e for e in locators if not e.get("interactable") and e.get("label")]

    ordered = (transient_inter + web_inter + content_inter)[:max_elements]
    sidebar_budget = min(sidebar_cap, max_elements - len(ordered))
    ordered += sidebar_inter[:sidebar_budget]
    static_budget = max(0, max_elements - len(ordered))
    ordered += static[:static_budget]

    label_counts: dict[str, int] = {}
    for e in ordered:
        lbl = (e.get("label") or "")[:_LABEL_CHARS].strip().lower()
        if lbl:
            label_counts[lbl] = label_counts.get(lbl, 0) + 1

    lines = []
    loc_map: dict[str, Any] = {}
    coords_map: dict[str, Any] = {}
    snapshots_map: dict[str, Any] = {}
    for i, e in enumerate(ordered):
        role = e.get("role", "").removeprefix("AX").lower() or "element"
        label = e.get("label", "")[:_LABEL_CHARS]
        container = (e.get("container") or "").strip()
        layer = (e.get("layer") or "").strip()
        is_dup = label_counts.get(label.strip().lower(), 0) > 1
        role_tag = f"{role} @{container}" if (container and is_dup) else role
        marker = "" if e.get("interactable") else " [static]"
        layer_note = f" (in open {layer})" if layer else ""
        lines.append(f"[{i:02d}]{marker} <{role_tag}> {label}{layer_note}")
        locator = e.get("locator", "")
        if locator:
            loc_map[str(i)] = locator
            loc_map[f"{i:02d}"] = locator
        if e.get("center_x") is not None and e.get("center_y") is not None:
            coords_map[str(i)] = (int(e["center_x"]), int(e["center_y"]), label)
        snapshots_map[str(i)] = {
            "role": e.get("role", ""),
            "label": e.get("label", ""),
            "identifier": e.get("identifier", ""),
            "layer": layer,
            "dialog_text": e.get("dialog_text", ""),
            "enabled": bool(e.get("enabled", True)),
            "focused": bool(e.get("focused", False)),
            "is_default": bool(e.get("is_default", False)),
        }

    return "\n".join(lines), loc_map, coords_map, snapshots_map


def _format_locator_tree(locators: list[dict[str, Any]]) -> str:
    lines = []
    for e in locators:
        if not e.get("interactable") or not e.get("label"):
            continue
        role = e.get("role", "")
        label = e.get("label", "")
        enabled = "enabled" if e.get("enabled", True) else "disabled"
        lines.append(f'[{role}] "{label[:_TREE_LABEL_CHARS]}" {enabled}')
        if len(lines) >= _TREE_LINE_LIMIT:
            break
    return "\n".join(lines)
