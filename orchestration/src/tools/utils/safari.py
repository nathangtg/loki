from __future__ import annotations

import logging
import subprocess

LOGGER = logging.getLogger(__name__)


def _run_osascript(script: str, timeout: float) -> str:
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if res.returncode == 0:
            return res.stdout or ""
    except Exception as exc:
        LOGGER.debug("safari: osascript failed: %s", exc)
    return ""


def read_safari_front_url() -> str:
    script = """
    tell application "Safari"
        if (count of documents) is 0 then return ""
        return URL of front document
    end tell
    """
    return _run_osascript(script, timeout=2).strip()


def read_safari_front_document() -> tuple[str, str]:
    script = """
    tell application "Safari"
        if (count of documents) is 0 then return ""
        set docTitle to name of front document
        set docText to text of front document
        return docTitle & "|||" & docText
    end tell
    """
    raw = _run_osascript(script, timeout=4).strip()
    if not raw:
        return "", ""
    if "|||" not in raw:
        return "", _clean_safari_text(raw)[:3500]
    title, text = raw.split("|||", 1)
    return title.strip(), _clean_safari_text(text)[:3500]


def read_safari_front_page() -> tuple[str, str, str]:
    """One AppleScript round trip for URL, title and text instead of two."""
    script = """
    tell application "Safari"
        if (count of documents) is 0 then return ""
        set docURL to URL of front document
        set docTitle to name of front document
        set docText to text of front document
        return docURL & "|||" & docTitle & "|||" & docText
    end tell
    """
    raw = _run_osascript(script, timeout=4).strip()
    if not raw:
        return "", "", ""
    parts = raw.split("|||", 2)
    if len(parts) == 1:
        return "", "", _clean_safari_text(parts[0])[:3500]
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip(), ""
    return parts[0].strip(), parts[1].strip(), _clean_safari_text(parts[2])[:3500]


def _clean_safari_text(text: str) -> str:
    cleaned = (text or "").strip()
    idx = cleaned.find("Search Results")
    if 0 < idx < 800:
        cleaned = cleaned[idx:]
    return cleaned