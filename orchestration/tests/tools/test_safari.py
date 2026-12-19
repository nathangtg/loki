from __future__ import annotations

from src.tools.utils import safari


def test_read_safari_front_page_parses_merged_result(monkeypatch):
    monkeypatch.setattr(
        safari,
        "_run_osascript",
        lambda script, timeout: "https://example.com|||Example Title|||Some text with ||| separator",
    )
    url, title, text = safari.read_safari_front_page()
    assert url == "https://example.com"
    assert title == "Example Title"
    assert text == "Some text with ||| separator"


def test_read_safari_front_page_handles_empty(monkeypatch):
    monkeypatch.setattr(safari, "_run_osascript", lambda script, timeout: "")
    assert safari.read_safari_front_page() == ("", "", "")


def test_read_safari_front_page_handles_partial(monkeypatch):
    monkeypatch.setattr(safari, "_run_osascript", lambda script, timeout: "https://example.com|||Title Only")
    url, title, text = safari.read_safari_front_page()
    assert url == "https://example.com"
    assert title == "Title Only"
    assert text == ""


def test_read_safari_front_document_and_url_still_work(monkeypatch):
    monkeypatch.setattr(safari, "_run_osascript", lambda script, timeout: "Title|||Body text")
    assert safari.read_safari_front_document() == ("Title", "Body text")

    monkeypatch.setattr(safari, "_run_osascript", lambda script, timeout: "https://example.com")
    assert safari.read_safari_front_url() == "https://example.com"