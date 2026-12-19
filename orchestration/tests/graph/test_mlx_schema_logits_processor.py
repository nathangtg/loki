from __future__ import annotations

import numpy as np
import pytest

from src.graph.grammars import (
    ACTION_GRAMMAR,
    CLICK_OR_SCROLL_GRAMMAR,
    _constrain_index_grammar,
    build_skill_route_grammar_text,
    grammar_for_step,
    load_grammar,
)
from src.inference.mlx_grammar import (
    MlxSchemaLogitsProcessor,
    SchemaConstraintState,
    _build_vocab_table,
    build_mlx_logits_processor,
)


class _MockTokenizer:
    def __init__(self, tokens: list[str], eos_token_id: int = 0):
        self._tokens = tokens
        self.eos_token_id = eos_token_id
        self.vocab_size = len(tokens)

    def decode(self, ids: list[int], skip_special_tokens: bool = False) -> str:
        return "".join(self._tokens[i] for i in ids)


_VOCAB = [
    "<|im_end|>",       # 0: EOS
    "click",            # 1
    "navigate",         # 2
    "read_page",        # 3
    '"',                # 4
    "}",                # 5
    ',"',               # 6
    "url",              # 7
    "target",           # 8
    '":"',              # 9
    "[00]",             # 10
    "[03]",             # 11
    "[99]",             # 12
    "calendar",         # 13
    "spotify",          # 14
    "list_events_today",# 15
    "none",             # 16
]


def test_click_or_scroll_masks_out_navigate_and_extra_read_page_fields():
    tok = _MockTokenizer(_VOCAB, eos_token_id=0)
    proc = MlxSchemaLogitsProcessor(tok, CLICK_OR_SCROLL_GRAMMAR, initial_prefix='{"action":"')

    # Step 1: after '{"action":"', 'click' (1) and 'read_page' (3) allowed; 'navigate' (2) masked!
    mask_action = proc.compute_allowed_mask([])
    assert mask_action[1] is not False and bool(mask_action[1]) is True
    assert bool(mask_action[3]) is True
    assert bool(mask_action[2]) is False

    # Step 1b: after 'read_page' (no closing quote yet), '","' (6) must be masked!
    mask_after_name = proc.compute_allowed_mask([3])
    assert bool(mask_after_name[4]) is True   # '"'
    assert bool(mask_after_name[6]) is False  # ',"' blocked for 0-field read_page

    # Step 2: after 'read_page"', only '}' (5) is allowed — ',"' (6) and 'url' (7) are masked!
    mask_tail = proc.compute_allowed_mask([3, 4])
    assert bool(mask_tail[5]) is True
    assert bool(mask_tail[6]) is False
    assert bool(mask_tail[7]) is False

    # Step 3: after 'read_page"}', only EOS (0) is allowed!
    mask_done = proc.compute_allowed_mask([3, 4, 5])
    assert bool(mask_done[0]) is True
    assert not mask_done[1:].any()


def test_constrained_idx_tokens_mask_out_of_bounds_indices():
    pytest.importorskip("llama_cpp")
    tok = _MockTokenizer(_VOCAB, eos_token_id=0)
    compiled = grammar_for_step("Click Submit", valid_indices=("[00]", "[03]"))
    proc = build_mlx_logits_processor(tok, compiled, initial_prefix='{"action":"')
    assert proc is not None

    # Generated so far: click","target":"
    gen_ids = [1, 4, 6, 8, 9]
    mask_idx = proc.compute_allowed_mask(gen_ids)
    assert bool(mask_idx[10]) is True   # [00]
    assert bool(mask_idx[11]) is True   # [03]
    assert bool(mask_idx[12]) is False  # [99] masked!


def test_skill_route_enum_masks_non_candidate_skills():
    pytest.importorskip("llama_cpp")
    tok = _MockTokenizer(_VOCAB, eos_token_id=0)
    cal = type("Skill", (), {"name": "calendar", "intents": {"list_events_today": object()}})()
    grammar_text = build_skill_route_grammar_text([cal])
    compiled = load_grammar(grammar_text)
    proc = build_mlx_logits_processor(tok, compiled, initial_prefix='{"skill":')
    assert proc is not None

    # After opening quote: 'calendar' (13) and 'none' (16) allowed; 'spotify' (14) masked!
    mask_skill = proc.compute_allowed_mask([4])
    assert bool(mask_skill[13]) is True
    assert bool(mask_skill[16]) is True
    assert bool(mask_skill[14]) is False

    cloned = proc.clone()
    assert cloned is not proc


# ---------------------------------------------------------------------------
# Equivalence oracle: the pre-index brute-force implementations of the two
# hot masking methods, kept here so the indexed rewrite can be proven identical.
# ---------------------------------------------------------------------------


def _ref_mask_eos_only(vocab):
    mask = np.zeros(vocab.vocab_size, dtype=bool)
    for eid in vocab.eos_ids:
        if eid < vocab.vocab_size:
            mask[eid] = True
    return mask


def _ref_mask_literal_prefix(remaining_literal, vocab):
    mask = np.zeros(vocab.vocab_size, dtype=bool)
    if not remaining_literal:
        return _ref_mask_eos_only(vocab)
    for tid, s in enumerate(vocab.token_strs):
        if not s or tid in vocab.eos_ids:
            continue
        if remaining_literal.startswith(s):
            mask[tid] = True
    if not mask.any():
        ch = remaining_literal[0]
        for tid, s in enumerate(vocab.token_strs):
            if s.startswith(ch):
                mask[tid] = True
    return mask


def _ref_mask_enum_in_quotes(typed_so_far, choices, vocab, after_quote_by_choice=None):
    mask = np.zeros(vocab.vocab_size, dtype=bool)
    matching = [c for c in choices if c.startswith(typed_so_far)]
    if not matching:
        return vocab.quote_close_mask.copy()

    for tid, s in enumerate(vocab.token_strs):
        if not s or tid in vocab.eos_ids:
            continue
        if '"' in s:
            before_q, after_q = s.split('"', 1)
            candidate = typed_so_far + before_q
            if candidate in choices:
                if not after_q:
                    mask[tid] = True
                elif after_quote_by_choice is not None:
                    expected_after = after_quote_by_choice.get(candidate, "")
                    if expected_after.startswith(after_q):
                        mask[tid] = True
        else:
            candidate = typed_so_far + s
            if any(c.startswith(candidate) for c in matching):
                mask[tid] = True
    return mask


class _ReferenceSchemaConstraintState(SchemaConstraintState):
    """`SchemaConstraintState` with the brute-force masking methods swapped back in."""

    def _mask_literal_prefix(self, remaining_literal, vocab):
        return _ref_mask_literal_prefix(remaining_literal, vocab)

    def _mask_enum_in_quotes(self, typed_so_far, choices, vocab, after_quote_by_choice=None):
        return _ref_mask_enum_in_quotes(typed_so_far, choices, vocab, after_quote_by_choice)


# A richer synthetic vocabulary: multi-char prefixes, quote tokens, quote+tail
# tokens, index tokens and skill names, so every branch of the index rewrite is hit.
_EQUIV_VOCAB = [
    "<|im_end|>",       # 0: EOS
    " ",                # 1
    "c",                # 2
    "cl",               # 3
    "cli",              # 4
    "clic",             # 5
    "click",            # 6
    'click"',           # 7  (closes the quote exactly)
    'click","',         # 8  (closes quote + begins the expected tail)
    "n",                # 9
    "navigate",         # 10
    "read_page",        # 11
    "scroll",           # 12
    "fail",             # 13
    "done",             # 14
    '"',                # 15
    '","',              # 16
    '":"',              # 17
    ',"target":"',      # 18
    ',"url":"',         # 19
    ',"reason":"',      # 20
    "}",                # 21
    "target",           # 22
    "url",              # 23
    "[00]",             # 24
    "[03]",             # 25
    "[99]",             # 26
    "calendar",         # 27
    "spotify",          # 28
    "none",             # 29
    "list_events_today",# 30
]


def _assert_same_masks(new_state, ref_state, vocab, prefixes):
    for text in prefixes:
        new_mask = new_state.allowed_mask(text, vocab)
        ref_mask = ref_state.allowed_mask(text, vocab)
        assert np.array_equal(new_mask, ref_mask), f"mask mismatch for prefix {text!r}"


def test_indexed_literal_and_enum_masks_match_brute_force_on_action_grammar():
    tok = _MockTokenizer(_EQUIV_VOCAB, eos_token_id=0)
    vocab = _build_vocab_table(tok)
    initial = '{"action":"'
    new_state = SchemaConstraintState(ACTION_GRAMMAR, initial_prefix=initial)
    ref_state = _ReferenceSchemaConstraintState(ACTION_GRAMMAR, initial_prefix=initial)

    prefixes = [
        "",
        "c", "cl", "cli", "clic", "click", 'click"',
        'click","t', 'click","target":"', 'click","target":"[00]"',
        "n", "navigate", 'navigate","url":"', 'navigate","url":"h',
        'read_page"', 'fail","reason":"', 'done"',
    ]
    _assert_same_masks(new_state, ref_state, vocab, prefixes)


def test_indexed_literal_and_enum_masks_match_brute_force_on_index_tokens():
    tok = _MockTokenizer(_EQUIV_VOCAB, eos_token_id=0)
    vocab = _build_vocab_table(tok)
    grammar_text = _constrain_index_grammar(ACTION_GRAMMAR, ("[00]", "[03]"))
    initial = '{"action":"'
    new_state = SchemaConstraintState(grammar_text, initial_prefix=initial)
    ref_state = _ReferenceSchemaConstraintState(grammar_text, initial_prefix=initial)

    prefixes = [
        'click","target":"',
        'click","target":"[',
        'click","target":"[0',
        'click","target":"[00',
        'click","target":"[00]"',
        'click","target":"[99]"',
    ]
    _assert_same_masks(new_state, ref_state, vocab, prefixes)


def test_indexed_literal_and_enum_masks_match_brute_force_on_skill_route():
    tok = _MockTokenizer(_EQUIV_VOCAB, eos_token_id=0)
    vocab = _build_vocab_table(tok)
    cal = type("Skill", (), {"name": "calendar", "intents": {"list_events_today": object()}})()
    grammar_text = build_skill_route_grammar_text([cal])
    initial = '{"skill":"'
    new_state = SchemaConstraintState(grammar_text, initial_prefix=initial)
    ref_state = _ReferenceSchemaConstraintState(grammar_text, initial_prefix=initial)

    prefixes = [
        "",
        "c", "cal", "calendar", 'calendar"',
        'calendar","intent":"', 'calendar","intent":"l', 'calendar","intent":"list_events_today"',
        "n", "none", 'none"',
    ]
    _assert_same_masks(new_state, ref_state, vocab, prefixes)


def test_indexed_enum_mask_matches_brute_force_with_after_quote_tail():
    tok = _MockTokenizer(_EQUIV_VOCAB, eos_token_id=0)
    vocab = _build_vocab_table(tok)
    new_state = SchemaConstraintState(ACTION_GRAMMAR, initial_prefix="")
    ref_state = _ReferenceSchemaConstraintState(ACTION_GRAMMAR, initial_prefix="")

    choices = ["click", "navigate"]
    after = {"click": ',"target":"', "navigate": ',"url":"'}
    for typed in ("", "c", "cli", "click", "n", "navigate"):
        new_mask = new_state._mask_enum_in_quotes(typed, choices, vocab, after)
        ref_mask = ref_state._mask_enum_in_quotes(typed, choices, vocab, after)
        assert np.array_equal(new_mask, ref_mask), f"enum mask mismatch for typed={typed!r}"
