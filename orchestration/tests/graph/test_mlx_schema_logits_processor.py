from __future__ import annotations

import pytest

from src.graph.grammars import (
    CLICK_OR_SCROLL_GRAMMAR,
    build_skill_route_grammar_text,
    grammar_for_step,
    load_grammar,
)
from src.inference.mlx_grammar import MlxSchemaLogitsProcessor, build_mlx_logits_processor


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
