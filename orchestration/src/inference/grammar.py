from __future__ import annotations

import logging
from functools import lru_cache
from typing import Optional

LOGGER = logging.getLogger(__name__)

_COMMON = r"""
ws        ::= [ \t\n]{0,8}
digits    ::= [0-9]+
string    ::= "\"" ( [^"\\] | "\\" ["\\bfnrt/] )* "\""
bool      ::= "true" | "false"
"""

GENERIC_JSON_OBJECT_GRAMMAR = _COMMON + r"""
root   ::= ws object ws
object ::= "{" ws (pair (ws "," ws pair)*)? ws "}"
pair   ::= string ws ":" ws value
value  ::= object | array | string | number | bool | "null"
array  ::= "[" ws (value (ws "," ws value)*)? ws "]"
number ::= "-"? digits ("." digits)?
"""


@lru_cache(maxsize=256)
def _compile(grammar_text: str):
    from llama_cpp import LlamaGrammar

    return LlamaGrammar.from_string(grammar_text, verbose=False)


def grammar_cache_stats() -> dict[str, int]:
    info = _compile.cache_info()
    return {
        "hits": info.hits,
        "misses": info.misses,
        "currsize": info.currsize,
        "maxsize": info.maxsize or 0,
    }


def load_grammar(grammar_text: str):
    try:
        return _compile(grammar_text)
    except Exception as exc:
        LOGGER.warning("Grammar compilation failed, falling back to unconstrained: %s", exc)
        return None


def deterministic_json_prefix(grammar_text: Optional[str]) -> str:
    """Return the longest guaranteed JSON opening literal for a GBNF grammar."""
    if not grammar_text or not isinstance(grammar_text, str):
        return ""
    if 'navigate   ::= "{\\"action\\":\\"navigate\\",\\"url\\":" string "}"' in grammar_text:
        return '{"action":"navigate","url":"'
    if "action       ::=" in grammar_text or "action     ::=" in grammar_text or "action         ::=" in grammar_text:
        return '{"action":"'
    if '"{\\"steps\\":[' in grammar_text:
        return '{"steps":['
    if '"\\"step_complete\\":"' in grammar_text:
        return '{"step_complete":'
    if '"\\"skill\\":"' in grammar_text:
        return '{"skill":'
    if "object ::=" in grammar_text:
        return "{"
    return ""
