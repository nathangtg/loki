from __future__ import annotations

from collections import deque
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from src.tools.utils.ax_locator import _parse_pos_val, _parse_size_val, activate_pid, ax_attr
from src.tools.utils.cgevent_poster import get_poster

_GOOGLE_HOST_RE = re.compile(
    r"^(?:www\.)?google\.(?:com|co\.[a-z]{2}|com\.[a-z]{2}|[a-z]{2})$",
    re.IGNORECASE,
)
_EXCLUDED_ROLES = {"AXLandmarkComplementary", "AXLandmarkNavigation", "AXMenu", "AXMenuBar", "AXToolbar"}
_RESULT_CONTAINER_IDS = ("rso", "search", "center_col")
_CANCELLED = "Cancelled by user."


class SafariResultError(RuntimeError):
    pass


@dataclass(frozen=True)
class _Page:
    app: Any
    window: Any
    area: Any
    url: str
    pid: int | None = None


@dataclass(frozen=True)
class _Result:
    link: Any
    heading: Any
    title: str
    url: str


def _is_google_host(host: str) -> bool:
    return bool(host and _GOOGLE_HOST_RE.fullmatch(host.strip().lower()))


def _same_destination_site(actual_host: str, expected_host: str) -> bool:
    a = actual_host.strip().lower().removeprefix("www.").removeprefix("m.")
    b = expected_host.strip().lower().removeprefix("www.").removeprefix("m.")
    if not a or not b:
        return False
    if a == b:
        return True
    # Allow subdomain/mobile redirects within the same domain (e.g. en.wikipedia.org <-> en.m.wikipedia.org).
    a_parts = a.split(".")
    b_parts = b.split(".")
    return len(a_parts) >= 2 and len(b_parts) >= 2 and a_parts[-2:] == b_parts[-2:]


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


def _walk_bfs(root: Any, *, limit: int, skip_roles: frozenset[str] = frozenset()) -> Iterator[tuple[Any, str]]:
    queue: deque[tuple[Any, int]] = deque([(root, 0)])
    visited = 0
    while queue and visited < limit:
        node, depth = queue.popleft()
        visited += 1
        role = str(ax_attr(node, "AXRole") or "")
        if role in _EXCLUDED_ROLES or role in skip_roles:
            continue
        yield node, role
        if depth < 24:
            children = ax_attr(node, "AXChildren") or ()
            for child in children:
                queue.append((child, depth + 1))


def _extract_label(item: Any) -> str:
    for key in ("AXTitle", "AXDescription", "AXValue"):
        text = ax_attr(item, key)
        if text and str(text).strip():
            return str(text).strip()
    # Safari WebKit often places heading text in a child AXStaticText node rather than AXHeading.AXTitle.
    for child, role in _walk(item, limit=16):
        if child is item:
            continue
        if role in ("AXStaticText", "AXHeading", "AXLink"):
            for key in ("AXValue", "AXTitle", "AXDescription"):
                text = ax_attr(child, key)
                if text and str(text).strip():
                    return str(text).strip()
    return ""


def _has_accessibility_permission() -> bool:
    try:
        from ApplicationServices import AXIsProcessTrusted

        return bool(AXIsProcessTrusted())
    except (ImportError, OSError):
        return False


def _is_google_search_url(url: str) -> bool:
    parts = _url_parts(url)
    return bool(parts and _is_google_host(parts[0]) and parts[1:3] == (443, "/search"))


def _is_google_redirect_url(url: str) -> bool:
    parts = _url_parts(url)
    return bool(parts and _is_google_host(parts[0]) and parts[2] in ("/goto", "/url") and parts[3])


def _is_usable_result_url(url: str) -> bool:
    dest = _url_parts(url)
    if not dest:
        return False
    if _is_google_host(dest[0]):
        return _is_google_redirect_url(url)
    return True


def _bring_safari_to_front(page: _Page) -> None:
    if page.pid is None:
        return
    try:
        from ApplicationServices import AXUIElementPerformAction

        AXUIElementPerformAction(page.window, "AXRaise")
    except Exception:
        pass
    activate_pid(page.pid, wait_timeout=0.35)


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
        safari_pid = int(running.processIdentifier())
        app = AXUIElementCreateApplication(safari_pid)
        if AXUIElementSetMessagingTimeout(app, 0.5) != 0:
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
        # BFS skips large sidebar outlines so AXWebArea (only ~6 levels deep) is always reached first.
        skip_for_webarea = frozenset({"AXOutline", "AXTable", "AXList"})
        for window in windows:
            for node, role in _walk_bfs(window, limit=600, skip_roles=skip_for_webarea):
                if role != "AXWebArea":
                    continue
                page = _Page(app, window, node, _url(node), pid=safari_pid)
                if _is_google_search_url(page.url):
                    return page
                if fallback_page is None:
                    fallback_page = page
                break
        return fallback_page
    except (ImportError, AttributeError, OSError, ValueError):
        pass
    return None


def _find_results_container(area: Any) -> Any | None:
    fallback_by_id: dict[str, Any] = {}
    for node, _ in _walk(area, limit=500):
        ident = ax_attr(node, "AXDOMIdentifier") or ax_attr(node, "AXIdentifier")
        if ident == "rso":
            return node
        if ident in _RESULT_CONTAINER_IDS and ident not in fallback_by_id:
            fallback_by_id[str(ident)] = node
    for ident in _RESULT_CONTAINER_IDS[1:]:
        if ident in fallback_by_id:
            return fallback_by_id[ident]
    return None


def _find_web_result_sections(area: Any) -> list[Any]:
    sections: list[Any] = []
    for node, role in _walk(area, limit=2500):
        if role != "AXHeading":
            continue
        label = _extract_label(node).strip().lower()
        if label != "web results":
            continue
        parent = ax_attr(node, "AXParent")
        if parent is not None and parent not in sections:
            sections.append(parent)
    return sections


def _regular_result_at(page: _Page, position: int) -> _Result | None:
    if not _is_google_search_url(page.url):
        return None

    # Select only from Google's regular results container, not the Overview, ads above it, or sidebar.
    container = _find_results_container(page.area)
    containers = [container] if container is not None else _find_web_result_sections(page.area)
    if not containers:
        return None
    number = 0
    # Treat either link/heading nesting as a single result; don't visit its children again.
    for section in containers:
        for node, role in _walk(section, limit=300, stop_roles=("AXLink", "AXHeading")):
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
            heading_label = _extract_label(heading)
            if heading_label.strip().lower() in ("web results", "people also ask", "people also search for", "videos"):
                continue
            number += 1
            if number != position:
                continue
            title = heading_label or _extract_label(link)
            url = _url(link)
            enabled = ax_attr(link, "AXEnabled")
            # An unusable target doesn't shift the requested position to another result.
            if not title or not _is_usable_result_url(url) or (enabled is not None and not enabled):
                return None
            return _Result(link, heading, " ".join(title.split())[:120], url)
    return None


def _element_center(ref: Any) -> tuple[float, float] | None:
    position = _parse_pos_val(ax_attr(ref, "AXPosition"))
    size = _parse_size_val(ax_attr(ref, "AXSize"))
    if not position or not size or min(size) <= 0:
        return None
    return position[0] + size[0] / 2, position[1] + size[1] / 2


def _scroll_into_view(ref: Any) -> bool:
    try:
        from ApplicationServices import AXUIElementPerformAction

        return AXUIElementPerformAction(ref, "AXScrollToVisible") == 0
    except Exception:
        return False


def _is_visible(page: _Page, result: _Result) -> bool:
    from ApplicationServices import AXUIElementCopyElementAtPosition

    center = _element_center(result.heading) or _element_center(result.link)
    if center is None:
        return False
    error, hit = AXUIElementCopyElementAtPosition(page.app, center[0], center[1], None)
    if error != 0:
        return False
    for _ in range(12):
        if hit is None:
            return False
        if hit == result.link or hit == result.heading:
            return True
        hit = ax_attr(hit, "AXParent")
    return False


def _press(link: Any) -> bool:
    from ApplicationServices import AXUIElementGetPid, AXUIElementPerformAction

    for action in ("AXPress", "AXOpen", "AXConfirm"):
        if AXUIElementPerformAction(link, action) == 0:
            return True

    center = _element_center(link)
    if center is None:
        return False
    target_pid: int | None = None
    try:
        err_pid, pid_val = AXUIElementGetPid(link, None)
        if err_pid == 0 and pid_val:
            target_pid = int(pid_val)
    except Exception:
        pass
    post_res = get_poster().click(center[0], center[1], target_pid=target_pid, mode="drive")
    return post_res.ok


def _wait_for_destination(page: _Page, result: _Result, cancelled: Callable[[], bool]) -> bool:
    expected = _url_parts(result.url)
    if expected is None:
        return False
    is_redirect = _is_google_redirect_url(result.url)
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline and not cancelled():
        current = _focused_page()
        if current is not None:
            if current.window != page.window:
                return False
            cur_parts = _url_parts(current.url)
            if cur_parts == expected:
                return True
            if (
                cur_parts is not None
                and not _is_google_search_url(current.url)
                and (
                    (is_redirect and not _is_google_host(cur_parts[0]))
                    or _same_destination_site(cur_parts[0], expected[0])
                )
            ):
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
    if page.pid is not None:
        _bring_safari_to_front(page)
        refreshed = _focused_page()
        if refreshed is not None and _is_google_search_url(refreshed.url):
            page = refreshed
    result = _regular_result_at(page, position)
    if result is None:
        raise SafariResultError(f"I couldn't identify result {position} on this Safari page. Nothing was clicked.")
    if not _is_visible(page, result):
        if _scroll_into_view(result.link):
            time.sleep(0.2)
            refreshed = _focused_page()
            if refreshed is not None and _is_google_search_url(refreshed.url):
                page = refreshed
                refreshed_result = _regular_result_at(page, position)
                if refreshed_result is not None:
                    result = refreshed_result
    if not _is_visible(page, result):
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
