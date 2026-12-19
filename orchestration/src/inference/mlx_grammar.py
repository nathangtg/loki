from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np

from src.inference.grammar import get_grammar_text

LOGGER = logging.getLogger(__name__)

_MASK_VALUE = -1e9
_VOCAB_CACHE: dict[int, "_VocabTable"] = {}


@dataclass
class _VocabTable:
    vocab_size: int
    token_strs: list[str]
    eos_ids: frozenset[int]
    # Token string -> ids and first character -> ids, so prefix lookups are O(len(prefix))
    # instead of a scan over all vocab_size token strings per generated token.
    by_str: dict[str, list[int]]
    by_first_char: dict[str, list[int]]
    # Precomputed numpy boolean masks (1 = allowed) for fast O(1) string/whitespace steps
    safe_str_mask: np.ndarray
    quote_close_mask: np.ndarray
    ws_mask: np.ndarray


def _build_vocab_table(tokenizer: Any) -> _VocabTable:
    key = id(tokenizer)
    cached = _VOCAB_CACHE.get(key)
    if cached is not None:
        return cached

    vocab_size = int(getattr(tokenizer, "vocab_size", 0) or len(tokenizer.get_vocab()))
    token_strs = [""] * vocab_size
    for tid in range(vocab_size):
        try:
            token_strs[tid] = tokenizer.decode([tid], skip_special_tokens=False)
        except Exception:
            try:
                token_strs[tid] = tokenizer.decode([tid])
            except Exception:
                token_strs[tid] = ""

    eos_ids: set[int] = set()
    eos_id = getattr(tokenizer, "eos_token_id", None)
    if isinstance(eos_id, int):
        eos_ids.add(eos_id)
    elif isinstance(eos_id, (list, tuple, set)):
        eos_ids.update(int(x) for x in eos_id)
    for tok_id, s in enumerate(token_strs):
        if s in ("<|im_end|>", "<end_of_turn>", "<|endoftext|>", "</s>"):
            eos_ids.add(tok_id)

    by_str: dict[str, list[int]] = {}
    by_first_char: dict[str, list[int]] = {}
    for tid, s in enumerate(token_strs):
        by_str.setdefault(s, []).append(tid)
        if s:
            by_first_char.setdefault(s[0], []).append(tid)

    safe_str = np.zeros(vocab_size, dtype=bool)
    quote_close = np.zeros(vocab_size, dtype=bool)
    ws = np.zeros(vocab_size, dtype=bool)

    for tid, s in enumerate(token_strs):
        if not s or tid in eos_ids:
            continue
        if s.strip() == "" and all(c in " \t\n" for c in s):
            ws[tid] = True
        # Safe interior JSON string token: no unescaped quote, backslash, or newline/control chars
        if '"' not in s and "\\" not in s and "\n" not in s and "\r" not in s and "\t" not in s:
            if all(ord(c) >= 32 for c in s):
                safe_str[tid] = True
        if '"' in s and not s.startswith("\\"):
            # Allow closing quote (optionally followed by whitespace/comma/brace)
            quote_close[tid] = True

    table = _VocabTable(
        vocab_size=vocab_size,
        token_strs=token_strs,
        eos_ids=frozenset(eos_ids),
        by_str=by_str,
        by_first_char=by_first_char,
        safe_str_mask=safe_str,
        quote_close_mask=quote_close,
        ws_mask=ws,
    )
    _VOCAB_CACHE[key] = table
    return table


def _parse_idx_tokens(grammar_text: str) -> list[str]:
    m = re.search(r"idx-token\s*::=\s*(.+)", grammar_text)
    if not m:
        return []
    return re.findall(r'"\\"([^"\\]+)\\""', m.group(1))


def _parse_enum_rule(grammar_text: str, rule_name: str) -> list[str]:
    m = re.search(rf"{re.escape(rule_name)}\s*::=\s*(.+)", grammar_text)
    if not m:
        return []
    return re.findall(r'"\\"([^"\\]+)\\""', m.group(1))


def _parse_action_variants(grammar_text: str) -> dict[str, list[tuple[str, str]]]:
    variants: dict[str, list[tuple[str, str]]] = {}
    rule_names_m = re.search(r"action\s*::=\s*(.+)", grammar_text)
    if not rule_names_m:
        return variants
    allowed_rules = {r.strip() for r in rule_names_m.group(1).split("|") if r.strip()}

    for line in grammar_text.splitlines():
        m = re.match(r"^\s*([a-z0-9_-]+)\s*::=\s*(.+)$", line)
        if not m:
            continue
        rname, body = m.groups()
        if rname not in allowed_rules:
            continue
        # Extract {"action":"<name>", "field": <type>, ...}
        act_m = re.search(r'\\"action\\":\\"([^"\\]+)\\"', body)
        if not act_m:
            continue
        act_name = act_m.group(1)
        fields: list[tuple[str, str]] = []
        for fm in re.finditer(r'\\"([a-z_]+)\\":\"\s+(string|idx-token|bool)', body):
            fname, ftype = fm.group(1), fm.group(2)
            if fname != "action":
                fields.append((fname, ftype))
        variants[act_name] = fields
    return variants


class SchemaConstraintState:
    def __init__(self, grammar_text: str, initial_prefix: str = "") -> None:
        self.grammar_text = grammar_text
        self.initial_prefix = initial_prefix
        self.idx_tokens = _parse_idx_tokens(grammar_text)
        self.action_variants = _parse_action_variants(grammar_text)
        self.skill_enum = _parse_enum_rule(grammar_text, "skill-enum")
        self.intent_enum = _parse_enum_rule(grammar_text, "intent-enum")
        self.is_skill_route = '"\\"skill\\":"' in grammar_text
        self.is_reflect = '"\\"step_complete\\":"' in grammar_text

    def allowed_mask(self, generated_text: str, vocab: _VocabTable) -> np.ndarray:
        full = self.initial_prefix + generated_text
        if self.action_variants:
            return self._mask_action_json(full, vocab)
        if self.is_skill_route and self.skill_enum:
            return self._mask_skill_route(full, vocab)
        return self._mask_generic_json(full, vocab)

    def _mask_eos_only(self, vocab: _VocabTable) -> np.ndarray:
        mask = np.zeros(vocab.vocab_size, dtype=bool)
        for eid in vocab.eos_ids:
            if eid < vocab.vocab_size:
                mask[eid] = True
        return mask

    def _mask_literal_prefix(self, remaining_literal: str, vocab: _VocabTable) -> np.ndarray:
        mask = np.zeros(vocab.vocab_size, dtype=bool)
        if not remaining_literal:
            return self._mask_eos_only(vocab)
        # Mark the ids of every token string that is a prefix of the remaining literal.
        by_str = vocab.by_str
        for i in range(1, len(remaining_literal) + 1):
            for tid in by_str.get(remaining_literal[:i], ()):
                if tid not in vocab.eos_ids:
                    mask[tid] = True
        if not mask.any():
            # Fallback: allow tokens whose first char matches remaining_literal[0]
            ch = remaining_literal[0]
            for tid in vocab.by_first_char.get(ch, ()):
                mask[tid] = True
        return mask

    def _mask_enum_in_quotes(
        self,
        typed_so_far: str,
        choices: list[str],
        vocab: _VocabTable,
        after_quote_by_choice: Optional[dict[str, str]] = None,
    ) -> np.ndarray:
        mask = np.zeros(vocab.vocab_size, dtype=bool)
        matching = [c for c in choices if c.startswith(typed_so_far)]
        if not matching:
            return vocab.quote_close_mask.copy()

        by_str = vocab.by_str
        eos = vocab.eos_ids

        def _mark(s: str) -> None:
            for tid in by_str.get(s, ()):
                if not s or tid in eos:
                    continue
                mask[tid] = True

        for c in matching:
            rem = c[len(typed_so_far) :]
            # No-quote tokens: every prefix of this choice's remainder extends a matching prefix.
            for i in range(1, len(rem) + 1):
                _mark(rem[:i])
            # Tokens that close the quote exactly, or continue into the expected tail.
            _mark(rem + '"')
            expected_after = after_quote_by_choice.get(c, "") if after_quote_by_choice is not None else ""
            for i in range(1, len(expected_after) + 1):
                _mark(rem + '"' + expected_after[:i])
        return mask

    def _mask_string_body(self, vocab: _VocabTable) -> np.ndarray:
        return vocab.safe_str_mask | vocab.quote_close_mask

    @staticmethod
    def _consume_json_string(text: str, start: int) -> tuple[Optional[str], int]:
        i = start
        chars: list[str] = []
        escaped = False
        while i < len(text):
            c = text[i]
            if escaped:
                chars.append(c)
                escaped = False
            elif c == "\\":
                chars.append(c)
                escaped = True
            elif c == '"':
                return "".join(chars), i + 1
            else:
                chars.append(c)
            i += 1
        return None, i

    def _mask_action_json(self, full: str, vocab: _VocabTable) -> np.ndarray:
        stripped = full.lstrip()
        prefix = '{"action":"'
        if len(stripped) < len(prefix):
            return self._mask_literal_prefix(prefix[len(stripped) :], vocab)
        if not stripped.startswith(prefix):
            return self._mask_generic_json(full, vocab)

        pos = len(prefix)
        act_name, next_pos = self._consume_json_string(stripped, pos)
        if act_name is None:
            after_map = {
                name: (f',"{flds[0][0]}":"' if flds else "}")
                for name, flds in self.action_variants.items()
            }
            return self._mask_enum_in_quotes(
                stripped[pos:],
                list(self.action_variants.keys()),
                vocab,
                after_quote_by_choice=after_map,
            )

        if act_name not in self.action_variants:
            return self._mask_eos_only(vocab)

        fields = self.action_variants[act_name]
        cur = next_pos
        for fname, ftype in fields:
            key_lit = f',"{fname}":"'
            rem_text = stripped[cur:]
            if len(rem_text) < len(key_lit):
                if key_lit.startswith(rem_text):
                    return self._mask_literal_prefix(key_lit[len(rem_text) :], vocab)
                return self._mask_eos_only(vocab)
            if not rem_text.startswith(key_lit):
                return self._mask_eos_only(vocab)
            cur += len(key_lit)
            val, end_pos = self._consume_json_string(stripped, cur)
            if val is None:
                if ftype == "idx-token" and self.idx_tokens:
                    return self._mask_enum_in_quotes(
                        stripped[cur:],
                        self.idx_tokens,
                        vocab,
                        after_quote_by_choice={t: "}" for t in self.idx_tokens},
                    )
                return self._mask_string_body(vocab)
            cur = end_pos

        tail = stripped[cur:]
        if not tail:
            return self._mask_literal_prefix("}", vocab)
        if tail.startswith("}"):
            return self._mask_eos_only(vocab)
        return self._mask_eos_only(vocab)

    def _mask_skill_route(self, full: str, vocab: _VocabTable) -> np.ndarray:
        stripped = full.lstrip()
        prefix = '{"skill":"'
        if len(stripped) < len(prefix):
            return self._mask_literal_prefix(prefix[len(stripped) :], vocab)
        if not stripped.startswith(prefix):
            return self._mask_generic_json(full, vocab)

        pos = len(prefix)
        skill_val, next_pos = self._consume_json_string(stripped, pos)
        if skill_val is None:
            return self._mask_enum_in_quotes(stripped[pos:], self.skill_enum, vocab)

        intent_lit = ',"intent":"'
        rem = stripped[next_pos:]
        if len(rem) < len(intent_lit):
            if intent_lit.startswith(rem):
                return self._mask_literal_prefix(intent_lit[len(rem) :], vocab)
            return self._mask_generic_json(full, vocab)
        if not rem.startswith(intent_lit):
            return self._mask_generic_json(full, vocab)

        pos2 = next_pos + len(intent_lit)
        intent_val, end2 = self._consume_json_string(stripped, pos2)
        if intent_val is None:
            return self._mask_enum_in_quotes(stripped[pos2:], self.intent_enum, vocab)

        params_lit = ',"params":{'
        rem2 = stripped[end2:]
        if len(rem2) < len(params_lit):
            if params_lit.startswith(rem2):
                return self._mask_literal_prefix(params_lit[len(rem2) :], vocab)
        return self._mask_generic_json(full, vocab)

    def _mask_generic_json(self, full: str, vocab: _VocabTable) -> np.ndarray:
        # Lightweight structural bracket balance check: stop once top-level {} closes.
        depth = 0
        in_str = False
        escaped = False
        started = False
        for c in full:
            if in_str:
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == "{":
                    started = True
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if started and depth == 0:
                        return self._mask_eos_only(vocab)
        if in_str:
            return self._mask_string_body(vocab)
        # Allow any non-EOS token until JSON closes
        mask = np.ones(vocab.vocab_size, dtype=bool)
        for eid in vocab.eos_ids:
            if eid < vocab.vocab_size:
                mask[eid] = False
        return mask


class MlxSchemaLogitsProcessor:
    def __init__(self, tokenizer: Any, grammar_text: str, initial_prefix: str = "") -> None:
        self._tokenizer = tokenizer
        self._vocab = _build_vocab_table(tokenizer)
        self._state = SchemaConstraintState(grammar_text, initial_prefix=initial_prefix)
        self._prompt_len: Optional[int] = None

    def clone(self) -> "MlxSchemaLogitsProcessor":
        return MlxSchemaLogitsProcessor(
            self._tokenizer,
            self._state.grammar_text,
            initial_prefix=self._state.initial_prefix,
        )

    def compute_allowed_mask(self, generated_ids: list[int]) -> np.ndarray:
        generated_text = (
            self._tokenizer.decode(generated_ids, skip_special_tokens=False)
            if generated_ids
            else ""
        )
        return self._state.allowed_mask(generated_text, self._vocab)

    def __call__(self, tokens: Any, logits: Any) -> Any:
        import mlx.core as mx

        token_list = tokens.tolist() if hasattr(tokens, "tolist") else list(tokens)
        if self._prompt_len is None:
            self._prompt_len = len(token_list)
        generated_ids = [int(t) for t in token_list[self._prompt_len :]]
        allowed = self.compute_allowed_mask(generated_ids)

        if not allowed.any():
            return logits

        bias = np.where(allowed, 0.0, _MASK_VALUE).astype(np.float32)
        logits_vocab = int(logits.shape[-1])
        if len(bias) < logits_vocab:
            padded = np.full(logits_vocab, _MASK_VALUE, dtype=np.float32)
            padded[: len(bias)] = bias
            bias = padded
        elif len(bias) > logits_vocab:
            bias = bias[:logits_vocab]
        mx_bias = mx.array(bias)
        if logits.ndim == 2:
            mx_bias = mx_bias[None, :]
        return logits + mx_bias


def build_mlx_logits_processor(
    tokenizer: Any,
    grammar: object,
    initial_prefix: str = "",
) -> Optional[MlxSchemaLogitsProcessor]:
    grammar_text = get_grammar_text(grammar)
    if not grammar_text:
        return None
    try:
        return MlxSchemaLogitsProcessor(tokenizer, grammar_text, initial_prefix=initial_prefix)
    except Exception as exc:
        LOGGER.debug("mlx_grammar: failed to build logits processor: %s", exc)
        return None
