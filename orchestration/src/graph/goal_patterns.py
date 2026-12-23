from __future__ import annotations

import re
from dataclasses import dataclass


_DIRECT_WEB_SEARCH_RE = re.compile(
    r"^(?:hey\s+loki[,\s]*|loki[,\s]*|please\s+|can\s+you\s+(?:please\s+)?|could\s+you\s+(?:please\s+)?)*"
    r"(?:search(?:\s+(?:google|safari|the\s+web|online|up))?(?:\s+for)?|look\s+up|google)\s+(.+?)"
    r"(?:\s+(?:in|on)\s+(?:safari|google|the\s+browser|edge|chrome))?"
    r"(?:\s+for\s+me)?(?:\s+please)?$",
    re.IGNORECASE,
)


_DIRECT_WEATHER_RE = re.compile(
    r"^(?:hey\s+loki[,\s]*|loki[,\s]*|please\s+|can\s+you\s+(?:please\s+)?)?"
    r"(?:what(?:'s|\s+is)\s+the\s+weather|how(?:'s|\s+is)\s+the\s+weather|check\s+(?:the\s+)?weather)\s+(?:in|at|for)\s+(.+?)"
    r"(?:\s+right\s+now|\s+today|\s+for\s+me)?$",
    re.IGNORECASE,
)


_NON_BROWSER_APP_RE = re.compile(
    r"\b("
    r"spotify|notes|mail|calendar|reminders|finder|photos|messages|calculator|terminal|"
    r"contacts|music|preview|excel|pages|numbers|keynote|teams|zoom|system\s+settings|clipboard|spotlight"
    r")\b",
    re.IGNORECASE,
)


_COMPOUND_SEARCH_FOLLOWUP_RE = re.compile(
    r"(?:"
    r"\band\s+(?:then\s+)?(?:tell|read|find|click|select|open|show|summarize|explain|give|pick|choose|check|get|see|write|type|save|extract)\b"
    r"|\bthen\s+(?:tell|read|find|click|select|open|show|summarize|explain|give|pick|choose|check|get|see)\b"
    r"|\b(?:tell|give|read|find|show)\s+me\s+(?:a|an|the|some)?\s*(?:fun\s+fact|fact|summary|answer|info|information|details?)\b"
    r"|\b(?:login|log\s+in)\b"
    r")",
    re.IGNORECASE,
)


def is_compound_web_goal(goal: str) -> bool:
    clean = " ".join((goal or "").split()).strip()
    return bool(_COMPOUND_SEARCH_FOLLOWUP_RE.search(clean))


_SAFARI_STATUS_RE = re.compile(
    r"\bsafari\b.*\b(?:what|which)\b|\b(?:what|which)\b.*\bsafari\b|"
    r"\b(?:what|which)\b.*\b(?:tabs?|windows?)\b.*\bopen\b|\b(?:list|read\s+out)\b.*\bsafari\b",
    re.IGNORECASE,
)


_SAFARI_STATUS_TOPIC_RE = re.compile(
    r"\b(?:open|tabs?|windows?|showing|displayed|on\s+(?:my\s+)?(?:screen|safari)|looking\s+at|viewing)\b",
    re.IGNORECASE,
)


_INFO_QUESTION_RE = re.compile(
    r"^(?:(?:hey\s+)?loki[,\s]*)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?"
    r"(?:tell\s+me|what|which|who|where|how\s+many|is\s+there|are\s+there|describe|read\s+out)\b",
    re.IGNORECASE,
)

_RESULT_POSITIONS = {"first": 1, "top": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3}
_ORDINAL_SELECTION_RE = re.compile(
    r"^(?:(?:hey\s+)?loki[,\s]+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?"
    r"(?:click(?:\s+on)?|tap(?:\s+on)?|select|choose|pick|open)\s+(?:the\s+)?"
    rf"({'|'.join(_RESULT_POSITIONS)})\b",
    re.IGNORECASE,
)
_SEARCH_LIST_RE = re.compile(
    r"\s*(?:[.!?,]\s*)?(?:visible\s+)?"
    r"(?:(?:chrome\s+|google\s+)?search\s+(?:suggestions?|results?)\b"
    r"|(?:suggestions?|results?|one)\s+(?:in|on)\s+(?:google\s+chrome|chrome|safari|(?:the\s+)?browser)\b)",
    re.IGNORECASE,
)
_SAFARI_PAGE_RESULT_RE = re.compile(
    r"\s+(?:(?:visible|regular|organic)\s+)?(?:(?:google\s+)?search\s+)?result"
    r"(?:\s+(?:in\s+(?:safari|this\s+tab)|on\s+(?:this|the)\s+page))?(?:\s+please)?[.!?]*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SearchSelection:
    position: int
    page_result: bool


def match_search_selection(goal: str) -> SearchSelection | None:
    clean = " ".join(goal.split())
    match = _ORDINAL_SELECTION_RE.match(clean)
    if match is None:
        return None
    position = _RESULT_POSITIONS[match.group(1).lower()]
    if _SAFARI_PAGE_RESULT_RE.fullmatch(clean, match.end()):
        return SearchSelection(position, page_result=True)
    if _SEARCH_LIST_RE.match(clean, match.end()):
        return SearchSelection(position, page_result=False)
    return None


def is_safari_status_query(goal: str) -> bool:
    clean = " ".join((goal or "").split()).strip()
    return (
        bool(_SAFARI_STATUS_RE.search(clean))
        and bool(_SAFARI_STATUS_TOPIC_RE.search(clean))
        and not is_compound_web_goal(clean)
    )


_ACTIVE_PAGE_SUMMARY_RE = re.compile(
    r"^(?:(?:hey\s+)?loki[,\s]+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?"
    r"(?:"
    r"(?:summarize|summarise|explain|describe|read|tl;?dr)"
    r"\s+(?:(?:the|this|that|my)\s+)?(?:(?:current|open|active|safari)\s+)*(?:page|article|site|tab|webpage|it)(?:\s+for\s+me)?"
    r"|(?:give|tell)\s+me\s+(?:a\s+)?(?:summary|overview|tl;?dr|gist|highlights?)"
    r"(?:\s+of\s+(?:(?:the|this|that|my)\s+)?(?:(?:current|open|active|safari)\s+)*(?:page|article|site|tab|webpage|it))?"
    r"|tell\s+me\s+about\s+(?:(?:the|this|that|my)\s+)?(?:(?:current|open|active|safari)\s+)*(?:page|article|site|tab|webpage|it)"
    r"|what(?:'s|\s+is|\s+are)\s+(?:this|that|the\s+current|my)\s+(?:page|article|tab|webpage)\s+about"
    r"|what(?:'s|\s+is|\s+are)\s+(?:available\s+|shown\s+|displayed\s+)?on\s+(?:this|that|my|the\s+current)\s+(?:page|article|tab|webpage|screen)"
    r"|what\s+does\s+(?:this|that|the\s+current)\s+(?:page|article|tab|webpage)\s+say"
    r")(?:\s+please)?[.!?]*$",
    re.IGNORECASE,
)

_ACTIVE_PAGE_EXCLUDED_RE = re.compile(
    r"\b(?:search|google|click|tap|scroll|open|navigate|go\s+to|send|type|write|login|log\s+in|and\s+then|then)\b",
    re.IGNORECASE,
)


def is_active_page_summary_goal(goal: str) -> bool:
    clean = " ".join((goal or "").split()).strip()
    if not clean or _NON_BROWSER_APP_RE.search(clean) or _ACTIVE_PAGE_EXCLUDED_RE.search(clean):
        return False
    return bool(_ACTIVE_PAGE_SUMMARY_RE.match(clean))


_UI_VERB_PREFIXES = (
    "open ",
    "launch ",
    "switch to ",
    "go to ",
    "read ",
    "click ",
    "tap ",
    "select ",
    "choose ",
    "pick ",
    "scroll ",
    "navigate ",
    "press ",
    "type ",
)
_EXPLICIT_SEARCH_TERMS = ("search", "google", "look up", "find online", "browse for")
_RESULT_REFERENCE_RE = re.compile(
    r"^(?:the\s+)?(?:first|second|third|1st|2nd|3rd|top|next|last)\s+(?:search\s+)?(?:result|link|item|one)$",
    re.IGNORECASE,
)


def is_bogus_web_search_dispatch(
    text: str,
    query: str,
    candidates: list,
) -> bool:
    """Returns True when an LLM tries to route a non-search UI/app/result step to web_search.search_web."""
    text_l = (text or "").strip().lower()
    query_l = (query or "").strip().lower()
    app_names = {a.lower() for s in candidates for a in getattr(s, "app_names", ())}
    has_explicit_search = any(k in text_l for k in _EXPLICIT_SEARCH_TERMS)
    if text_l.startswith(_UI_VERB_PREFIXES) and not has_explicit_search:
        return True
    if not query_l or query_l in app_names or query_l.startswith(_UI_VERB_PREFIXES):
        return True
    if _RESULT_REFERENCE_RE.match(query_l):
        return True
    return False


def is_info_question(goal: str) -> bool:
    return bool(_INFO_QUESTION_RE.search(" ".join((goal or "").split()).strip()))


def extract_direct_web_search_query(goal: str) -> str | None:
    clean = " ".join((goal or "").split()).strip().rstrip(".!?")
    if not clean or _NON_BROWSER_APP_RE.search(clean) or is_compound_web_goal(clean):
        return None
    m_weather = _DIRECT_WEATHER_RE.match(clean)
    if m_weather:
        loc = m_weather.group(1).strip()
        return f"weather in {loc}" if loc else None
    m_search = _DIRECT_WEB_SEARCH_RE.match(clean)
    if m_search:
        q = m_search.group(1).strip()
        return q if q else None
    return None
