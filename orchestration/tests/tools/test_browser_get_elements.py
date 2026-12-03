from __future__ import annotations

import hashlib

import pytest

import src.tools.browser_tools as browser_mod

JS_SHA256 = "f9549cac8f419eb187e03128298c3215ef132d6b88216535f46c0730ebba2229"


class _Page:
    def __init__(self, elements):
        self.elements = elements
        self.calls: list[tuple[str, str]] = []

    def evaluate(self, js, scope):
        self.calls.append((js, scope))
        if isinstance(self.elements, Exception):
            raise self.elements
        return self.elements


@pytest.fixture
def page(monkeypatch):
    holder = {}

    def install(elements):
        holder["page"] = _Page(elements)
        monkeypatch.setattr(browser_mod.BrowserConnection, "get_page", staticmethod(lambda: holder["page"]))
        return holder["page"]

    return install


def _run(value="all"):
    return browser_mod.BrowserGetElementsTool()._run(value)


def _el(selector, visible=True, **fields):
    return {"selector": selector, "visible": visible, **fields}


@pytest.mark.parametrize("value,scope", [("", "body"), ("all", "body"), ("ALL", "body"), ("  ", "body"), ("#main", "#main")])
def test_scope_defaults_to_the_whole_body(page, value, scope):
    p = page([])
    _run(value)
    assert p.calls[0][1] == scope


def test_the_page_script_is_sent_unchanged(page):
    p = page([])
    _run()
    assert hashlib.sha256(p.calls[0][0].encode()).hexdigest() == JS_SHA256


def test_empty_result_is_reported_with_the_scope(page):
    page([])
    assert _run("#main") == "No interactive elements found in '#main'."


def test_visible_and_hidden_elements_are_listed_with_selectors(page):
    page(
        [
            _el("#save", text="Save", id="save"),
            _el("input[name=\"q\"]", name="q", placeholder="Search"),
            _el("a:text-is(\"More\")", visible=False, text="More", parentMenu={"text": "Tools", "selector": "#tools"}),
            _el("#hid", visible=False, id="hid"),
            _el("div:nth-of-type(9)"),
            _el("#ghost", visible=False, name="only-name"),
        ]
    )
    assert _run() == "\n".join(
        [
            "Found 2 visible + 2 hidden:",
            "VISIBLE:",
            "  Save  → #save",
            "  q  → input[name=\"q\"]",
            "HIDDEN:",
            "  More  → a:text-is(\"More\")  [click \"Tools\" first]",
            "  hid  → #hid",
        ]
    )


def test_hidden_section_is_omitted_when_nothing_is_hidden(page):
    page([_el("#a", text="A")])
    assert _run() == "Found 1 visible + 0 hidden:\nVISIBLE:\n  A  → #a"


def test_label_prefers_text_then_id_then_name_then_placeholder(page):
    page([_el("s1", text="T", id="i", name="n", placeholder="p"), _el("s2", id="i", name="n"), _el("s3", name="n", placeholder="p"), _el("s4", placeholder="p")])
    lines = _run().splitlines()
    assert lines[2:] == ["  T  → s1", "  i  → s2", "  n  → s3", "  p  → s4"]


def test_errors_are_reported(page):
    page(RuntimeError("page closed"))
    assert _run() == "Error listing elements: page closed"
