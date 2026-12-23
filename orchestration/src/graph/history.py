from __future__ import annotations

from src.graph.config import HISTORY_KEEP_RECENT, HISTORY_SUMMARY_MAX_CHARS

SUMMARY_ACTION = "summary"

_LINE_TARGET_MAX = 40
_LINE_RESULT_MAX = 80
_SIDE_EFFECT_ACTIONS = frozenset(
    {"open_app", "navigate", "write_content", "type_content", "read_page", "web_search", "read_url"}
)
_FAILURE_MARKERS = ("error", "blocked", "cancelled", "failed", "timed out", "could not")


def is_summary_entry(entry: dict) -> bool:
    return entry.get("action") == SUMMARY_ACTION


def _is_salient_line(line: str) -> bool:
    low = line.lower()
    head = low.split(" ", 1)[0].strip()
    return head in _SIDE_EFFECT_ACTIONS or any(m in low for m in _FAILURE_MARKERS)


def _entry_line(entry: dict) -> str:
    target = str(entry.get("target", ""))[:_LINE_TARGET_MAX]
    result = str(entry.get("result", ""))[:_LINE_RESULT_MAX].replace("\n", " ")
    return f"{entry.get('action', '')} {target} -> {result}".strip()


def _cap_lines(lines: list[str], max_chars: int) -> str:
    if max_chars <= 0 or not lines:
        return ""
    kept = list(lines)
    # Drop oldest non-salient lines first so side effects and failures survive truncation.
    while len("\n".join(kept)) > max_chars and len(kept) > 1:
        drop_idx = next((i for i, ln in enumerate(kept[:-1]) if not _is_salient_line(ln)), 0)
        kept.pop(drop_idx)
    joined = "\n".join(kept)
    if len(joined) <= max_chars:
        return joined
    # Even the newest line is too long: keep its tail.
    return kept[-1][-max_chars:]


def summarize_if_needed(
    history: list[dict],
    keep_recent: int = HISTORY_KEEP_RECENT,
    max_chars: int = HISTORY_SUMMARY_MAX_CHARS,
) -> list[dict]:
    """Collapses old history entries into one ``summary`` entry, keeping the newest verbatim.

    Returns ``history`` unchanged when there is nothing to summarize so callers can detect a
    no-op by identity.
    """
    keep_recent = max(keep_recent, 0)
    entries = [e for e in history if not is_summary_entry(e)]

    older_count = len(entries) - keep_recent
    if older_count <= 0:
        return history

    older = entries[:older_count]
    recent = entries[older_count:]

    lines: list[str] = []
    for e in history:
        if is_summary_entry(e):
            lines.extend(ln for ln in str(e.get("result", "")).split("\n") if ln)
    lines.extend(_entry_line(e) for e in older)

    summary = {"action": SUMMARY_ACTION, "target": "", "result": _cap_lines(lines, max_chars)}
    return [summary, *recent]