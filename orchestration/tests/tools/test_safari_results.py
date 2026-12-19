from __future__ import annotations

import pytest

from src.tools.utils import safari_results as results


class _AX:
    def __init__(self, role, *children, title="", url="", identifier="", enabled=True):
        self.attributes = {
            "AXRole": role,
            "AXChildren": children,
            "AXTitle": title,
            "AXURL": url,
            "AXDOMIdentifier": identifier,
            "AXEnabled": enabled,
        }


@pytest.fixture
def safari(monkeypatch):
    first_heading = _AX("AXHeading", title="Manage tabs in Chrome - Android phone & tablet")
    first = _AX("AXLink", first_heading, url="https://support.google.com/chrome/answer/2376750")
    overview = _AX("AXGroup", _AX("AXLink", _AX("AXHeading", title="AI citation"), url="https://example.org/ai"))
    sidebar = _AX("AXLandmarkComplementary", _AX("AXLink", _AX("AXHeading", title="Sidebar"),
                                                url="https://example.org/sidebar"))
    decoration = _AX("AXLink", title="Cached", url="https://example.org/cache")
    second = _AX("AXHeading", _AX("AXLink", url="https://example.org/second"), title="Second result")
    organic = _AX("AXGroup", decoration, first, second, identifier="rso")
    page = results._Page(object(), object(), _AX("AXWebArea", overview, sidebar, organic), "https://www.google.com/search?q=start+a+new+tab")

    monkeypatch.setattr(results, "ax_attr", lambda ref, key: ref.attributes.get(key))
    monkeypatch.setattr(results, "_focused_page", lambda: page)
    monkeypatch.setattr(results, "_is_visible", lambda _page, _result: True)
    return page, organic, first, second


def test_selects_the_first_regular_result_not_the_ai_overview_or_sidebar(safari, monkeypatch):
    page, _, first, _ = safari
    presses = []
    approvals = []
    destination = results._Page(page.app, page.window, _AX("AXWebArea"), first.attributes["AXURL"])
    snapshots = iter((page, page, None, destination))
    monkeypatch.setattr(results, "_focused_page", lambda: next(snapshots))
    monkeypatch.setattr(results, "_press", lambda link: presses.append(link) or True)

    message = results.select_first_safari_result(authorize=approvals.append, cancelled=lambda: False)

    assert "Manage tabs in Chrome" in message
    assert approvals == ["Manage tabs in Chrome - Android phone & tablet"]
    assert presses == [first]


def test_also_handles_a_heading_that_wraps_the_result_link(safari):
    page, organic, _, second = safari
    organic.attributes["AXChildren"] = (second,)

    assert results._first_regular_result(page).url == "https://example.org/second"


@pytest.mark.parametrize("problem", ["changed_order", "different_window", "hidden", "cancelled", "denied", "offline_link", "unrecognized_page"])
def test_does_not_click_or_substitute_another_result(safari, monkeypatch, problem):
    page, organic, first, second = safari
    if problem == "hidden":
        monkeypatch.setattr(results, "_is_visible", lambda *_: False)
    elif problem == "offline_link":
        first.attributes["AXEnabled"] = False
    elif problem == "unrecognized_page":
        page = results._Page(page.app, page.window, page.area, "https://www.google.com.example/search")
        monkeypatch.setattr(results, "_focused_page", lambda: page)

    def authorize(_title):
        if problem == "changed_order":
            organic.attributes["AXChildren"] = (second, first)
        elif problem == "different_window":
            other = results._Page(page.app, object(), page.area, page.url)
            monkeypatch.setattr(results, "_focused_page", lambda: other)
        elif problem == "denied":
            return "Blocked."
        return None

    monkeypatch.setattr(results, "_press", lambda _: pytest.fail("No input should be posted"))
    with pytest.raises(results.SafariResultError):
        results.select_first_safari_result(authorize=authorize, cancelled=lambda: problem == "cancelled")


def test_does_not_report_success_when_the_click_destination_is_unverified(safari, monkeypatch):
    _, _, first, _ = safari
    presses = []
    monkeypatch.setattr(results, "_press", lambda link: presses.append(link) or True)
    monkeypatch.setattr(results, "_wait_for_destination", lambda *_: False)

    with pytest.raises(results.SafariResultError, match="couldn't verify"):
        results.select_first_safari_result(authorize=lambda _: None, cancelled=lambda: False)

    assert presses == [first]
