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


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.google.com/search?q=spongebob", True),
        ("https://www.google.com.sg/search?q=spongebob", True),
        ("https://www.google.co.uk/search?q=spongebob", True),
        ("https://google.de/search?q=spongebob", True),
        ("https://www.google.com.example/search?q=spongebob", False),
        ("https://evilgoogle.com/search?q=spongebob", False),
        ("https://example.org/search?q=spongebob", False),
    ],
)
def test_google_search_host_matching_accepts_regional_and_rejects_spoofed(url, expected):
    assert results._is_google_search_url(url) is expected


def test_extracts_title_from_child_static_text_and_fallback_search_container(monkeypatch):
    static = _AX("AXStaticText")
    static.attributes["AXValue"] = "SpongeBob SquarePants - Wikipedia"
    heading = _AX("AXHeading", static, title="")
    link = _AX("AXLink", heading, url="https://en.wikipedia.org/wiki/SpongeBob")
    container = _AX("AXGroup", link, identifier="search")
    page = results._Page(
        object(),
        object(),
        _AX("AXWebArea", container),
        "https://www.google.com.sg/search?q=spongebob",
    )
    monkeypatch.setattr(results, "ax_attr", lambda ref, key: ref.attributes.get(key))

    found = results._regular_result_at(page, 1)
    assert found is not None
    assert found.title == "SpongeBob SquarePants - Wikipedia"
    assert found.url == "https://en.wikipedia.org/wiki/SpongeBob"


def test_bfs_reaches_webarea_past_deep_bookmark_sidebar(monkeypatch):
    sidebar_rows = tuple(_AX("AXRow", title=f"Bookmark {i}") for i in range(700))
    sidebar = _AX("AXOutline", *sidebar_rows)
    webarea = _AX("AXWebArea", url="https://www.google.com/search?q=spongebob")
    window = _AX("AXWindow", _AX("AXSplitGroup", sidebar, _AX("AXTabGroup", _AX("AXScrollArea", webarea))))
    monkeypatch.setattr(results, "ax_attr", lambda ref, key: ref.attributes.get(key))

    found = next(
        (
            node
            for node, role in results._walk_bfs(window, limit=100, skip_roles=frozenset({"AXOutline"}))
            if role == "AXWebArea"
        ),
        None,
    )
    assert found is webarea


def test_same_destination_site_handles_mobile_and_www_redirects():
    assert results._same_destination_site("en.m.wikipedia.org", "en.wikipedia.org") is True
    assert results._same_destination_site("www.example.org", "example.org") is True
    assert results._same_destination_site("evil.org", "example.org") is False
