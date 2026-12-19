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
    third = _AX("AXLink", _AX("AXHeading", title="Third result"), url="https://example.org/third")
    organic = _AX("AXGroup", decoration, first, second, third, identifier="rso")
    page = results._Page(object(), object(), _AX("AXWebArea", overview, sidebar, organic), "https://www.google.com/search?q=start+a+new+tab")

    monkeypatch.setattr(results, "ax_attr", lambda ref, key: ref.attributes.get(key))
    monkeypatch.setattr(results, "_focused_page", lambda: page)
    monkeypatch.setattr(results, "_is_visible", lambda _page, _result: True)
    return page, organic, first, second, third


@pytest.mark.parametrize(("position", "title"), [
    (1, "Manage tabs in Chrome - Android phone & tablet"),
    (2, "Second result"),
    (3, "Third result"),
])
def test_selects_the_requested_regular_result_not_the_ai_overview_or_sidebar(safari, monkeypatch, position, title):
    page, _, first, second, third = safari
    link = (first, second.attributes["AXChildren"][0], third)[position - 1]
    presses = []
    approvals = []
    destination = results._Page(page.app, page.window, _AX("AXWebArea"), link.attributes["AXURL"])
    snapshots = iter((page, page, None, destination))
    monkeypatch.setattr(results, "_focused_page", lambda: next(snapshots))
    monkeypatch.setattr(results, "_press", lambda link: presses.append(link) or True)

    message = results.select_safari_result(position, authorize=approvals.append, cancelled=lambda: False)

    assert message == f"Opened result {position}: {title}."
    assert approvals == [title]
    assert presses == [link]


def test_an_unusable_earlier_result_does_not_renumber_the_list(safari):
    page, _, first, _, _ = safari
    first.attributes["AXEnabled"] = False

    assert results._regular_result_at(page, 2).url == "https://example.org/second"
    assert results._regular_result_at(page, 3).url == "https://example.org/third"


@pytest.mark.parametrize("problem", [
    "changed_order", "different_window", "hidden", "missing_second", "cancelled", "denied", "disabled", "unrecognized_page",
])
def test_does_not_click_or_substitute_another_result(safari, monkeypatch, problem):
    page, organic, first, second, third = safari
    if problem == "hidden":
        monkeypatch.setattr(results, "_is_visible", lambda *_: False)
    elif problem == "missing_second":
        organic.attributes["AXChildren"] = (first,)
    elif problem == "disabled":
        second.attributes["AXChildren"][0].attributes["AXEnabled"] = False
    elif problem == "unrecognized_page":
        page = results._Page(page.app, page.window, page.area, "https://www.google.com.example/search")
        monkeypatch.setattr(results, "_focused_page", lambda: page)

    def authorize(_title):
        if problem == "changed_order":
            organic.attributes["AXChildren"] = (first, third, second)
        elif problem == "different_window":
            other = results._Page(page.app, object(), page.area, page.url)
            monkeypatch.setattr(results, "_focused_page", lambda: other)
        elif problem == "denied":
            return "Blocked."
        return None

    monkeypatch.setattr(results, "_press", lambda _: pytest.fail("No input should be posted"))
    with pytest.raises(results.SafariResultError):
        results.select_safari_result(2, authorize=authorize, cancelled=lambda: problem == "cancelled")


def test_does_not_report_success_when_the_click_destination_is_unverified(safari, monkeypatch):
    _, _, first, _, _ = safari
    presses = []
    monkeypatch.setattr(results, "_press", lambda link: presses.append(link) or True)
    monkeypatch.setattr(results, "_wait_for_destination", lambda *_: False)

    with pytest.raises(results.SafariResultError, match="couldn't verify"):
        results.select_safari_result(1, authorize=lambda _: None, cancelled=lambda: False)

    assert presses == [first]
