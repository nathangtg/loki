from __future__ import annotations

import logging
import subprocess

LOGGER = logging.getLogger(__name__)


def read_safari_front_url() -> str:
    script = """
    tell application "Safari"
        if (count of documents) is 0 then return ""
        return URL of front document
    end tell
    """
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            return res.stdout.strip()
    except Exception as exc:
        LOGGER.debug("safari: URL read failed: %s", exc)
    return ""


def read_safari_front_document() -> tuple[str, str]:
    script = """
    tell application "Safari"
        if (count of documents) is 0 then return ""
        set docTitle to name of front document
        set docText to text of front document
        return docTitle & "|||" & docText
    end tell
    """
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=4,
        )
        if res.returncode != 0 or not (res.stdout or "").strip():
            return "", ""
        raw = res.stdout.strip()
        if "|||" not in raw:
            return "", _clean_safari_text(raw)[:3500]
        title, text = raw.split("|||", 1)
        return title.strip(), _clean_safari_text(text)[:3500]
    except Exception as exc:
        LOGGER.debug("safari: document read failed: %s", exc)
        return "", ""


def _clean_safari_text(text: str) -> str:
    cleaned = (text or "").strip()
    idx = cleaned.find("Search Results")
    if 0 < idx < 800:
        cleaned = cleaned[idx:]
    return cleaned
