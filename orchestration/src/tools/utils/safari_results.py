from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from src.tools.utils.ax_locator import _parse_pos_val, _parse_size_val, ax_attr

_GOOGLE_HOSTS = {"google.com", "www.google.com", "google.com.my", "www.google.com.my"}
_EXCLUDED_ROLES = {"AXLandmarkComplementary", "AXLandmarkNavigation", "AXMenu", "AXMenuBar", "AXToolbar"}
_CANCELLED = "Cancelled by user."


class SafariResultError(RuntimeError):
    pass


@dataclass(frozen=True)
class _Page:
    app: Any
    window: Any
    area: Any
    url: str


@dataclass(frozen=True)
class _Result:
    link: Any
    heading: Any
    title: str
    url: str


def _url(ref: Any) -> str:
    value = ax_attr(ref, "AXURL")
    return str(value.absoluteString()) if hasattr(value, "absoluteString") else str(value or "")


def _url_parts(url: str) -> tuple[str, int, str, str] | None:
    try:
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname and parts.username is None and parts.password is None:
            port = parts.port
            return parts.hostname, 443 if port is None else port, parts.path or "/", parts.query
    except ValueError:
        pass
    return None


def _walk(root: Any, *, limit: int, stop_roles: tuple[str, ...] = ()) -> Iterator[tuple[Any, str]]:
    stack = [(root, 0)]
    for _ in range(limit):
        if not stack:
            return
        node, depth = stack.pop()
        role = str(ax_attr(node, "AXRole") or "")
        # Safari nests AXWebArea inside AXTabGroup -> AXGroup -> AXScrollArea; never exclude AXTabGroup.
        if role in _EXCLUDED_ROLES:
            continue
        yield node, role
        if depth < 24 and role not in stop_roles:
            children = ax_attr(node, "AXChildren") or ()
            stack.extend((child, depth + 1) for child in reversed(children))


def _has_accessibility_permission() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted

        return bool(AXIsProcessTrusted())
    except (ImportError, OSError):
        return False


def _is_google_search_url(url: str) -> bool:
    parts = _url_parts(url)
    return bool(parts and parts[0] in _GOOGLE_HOSTS and parts[1:3] == (443, "/search"))


def _focused_page() -> _Page | None:
    try:
        from AppKit import NSWorkspace
        from ApplicationServices import AXIsProcessTrusted, AXUIElementCreateApplication, AXUIElementSetMessagingTimeout

        if not AXIsProcessTrusted():
            return None
        ws = NSWorkspace.sharedWorkspace()
        running = ws.frontmostApplication()
        if running is None or running.bundleIdentifier() != "com.apple.Safari":
            # Find Safari even when another window (LokiOrb, Terminal, etc.) currently holds focus.
            running = next(
                (app for app in ws.runningApplications() if app.bundleIdentifier() == "com.apple.Safari"),
                None,
            )
        if running is None:
            return None
        app = AXUIElementCreateApplication(running.processIdentifier())
        if AXUIElementSetMessagingTimeout(app, 0.25) != 0:
            return None

        windows: list[Any] = []
        for attr in ("AXFocusedWindow", "AXMainWindow"):
            win = ax_attr(app, attr)
            if win is not None and win not in windows:
                windows.append(win)
        for win in ax_attr(app, "AXWindows") or ():
            if win is not None and win not in windows:
                windows.append(win)

        fallback_page: _Page | None = None
        for window in windows:
            for node, role in _walk(window, limit=600):
                if role != "AXWebArea":
                    continue
                page = _Page(app, window, node, _url(node))
                if _is_google_search_url(page.url):
                    return page
                if fallback_page is None:
                    fallback_page = page
                break
        return fallback_page
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    return None


def _regular_result_at(page: _Page, position: int) -> _Result | None:
    source = _url_parts(page.url)
    if not source or source[0] not in _GOOGLE_HOSTS or source[1:3] != (443, "/search"):
        return None

    # Select only from Google's regular results container, not the Overview, ads above it, or sidebar.
    container = next((node for node, _ in _walk(page.area, limit=400)
                      if (ax_attr(node, "AXDOMIdentifier") or ax_attr(node, "AXIdentifier")) == "rso"), None)
    if container is None:
        return None
    number = 0
    # Treat either link/heading nesting as a single result; don't visit its children again.
    for node, role in _walk(container, limit=240, stop_roles=("AXLink", "AXHeading")):
        if role == "AXLink":
            link = node
            heading = next((x for x, r in _walk(link, limit=25) if r == "AXHeading"), None)
        elif role == "AXHeading":
            heading = node
            links = [x for x, r in _walk(heading, limit=25) if r == "AXLink"]
            if not links:
                continue
            if len(links) > 1:
                return None
            link = links[0]
        else:
            continue
        if heading is None:
            continue
        number += 1
        if number != position:
            continue
        title = next((str(text).strip() for item in (heading, link)
                      for key in ("AXTitle", "AXDescription", "AXValue")
                      if (text := ax_attr(item, key)) and str(text).strip()), "")
        url = _url(link)
        dest = _url_parts(url)
        enabled = ax_attr(link, "AXEnabled")
        # An unusable target doesn't shift the requested position to another result.
        if not title or not dest or dest[0] in _GOOGLE_HOSTS or (enabled is not None and not enabled):
            return None
        return _Result(link, heading, " ".join(title.split())[:120], url)
    return None


def _is_visible(page: _Page, result: _Result) -> bool:
    from ApplicationServices import AXUIElementCopyElementAtPosition

    position = _parse_pos_val(ax_attr(result.heading, "AXPosition"))
    size = _parse_size_val(ax_attr(result.heading, "AXSize"))
    if not position or not size or min(size) <= 0:
        return False
    error, hit = AXUIElementCopyElementAtPosition(page.app, position[0] + size[0] / 2, position[1] + size[1] / 2, None)
    if error != 0:
        return False
    for _ in range(12):
        if hit is None:
            return False
        if hit == result.link:
            return True
        hit = ax_attr(hit, "AXParent")
    return False


def _press(link: Any) -> bool:
    from ApplicationServices import AXUIElementPerformAction

    return AXUIElementPerformAction(link, "AXPress") == 0


def _wait_for_destination(page: _Page, result: _Result, cancelled: Callable[[], bool]) -> bool:
    expected = _url_parts(result.url)
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline and not cancelled():
        current = _focused_page()
        if current is not None:
            if current.window != page.window:
                return False
            if _url_parts(current.url) == expected:
                return True
        time.sleep(0.075)
    return False


def select_safari_result(
    position: int,
    *,
    authorize: Callable[[str], str | None],
    cancelled: Callable[[], bool],
) -> str:
    page = _focused_page()
    if page is None:
        if not _has_accessibility_permission():
            raise SafariResultError(
                "LOKI's server process does not have Accessibility permission yet. "
                "Enable your Terminal app (or Loki.app) in System Settings > Privacy & Security > Accessibility, "
                "then restart LOKI. Nothing was clicked."
            )
        raise SafariResultError(
            "Safari is not open with a Google search page. Run a web search in Safari first, then try again. Nothing was clicked."
        )
    result = _regular_result_at(page, position)
    if result is None or not _is_visible(page, result):
        raise SafariResultError(f"I couldn't identify visible result {position} on this Safari page. Nothing was clicked.")
    if cancelled():
        raise SafariResultError(_CANCELLED)
    blocked = authorize(result.title)
    if blocked:
        raise SafariResultError(blocked)

    current = _focused_page()
    if current is None or current != page or _regular_result_at(current, position) != result or not _is_visible(current, result):
        raise SafariResultError("The results or focused window changed before I could click. Nothing was clicked.")
    if cancelled():
        raise SafariResultError(_CANCELLED)
    if not _press(result.link) or not _wait_for_destination(page, result, cancelled):
        raise SafariResultError("I couldn't verify that Safari opened the selected result. I didn't try another click.")
    return f"Opened result {position}: {result.title}."
