from __future__ import annotations

import sys
import types

import pytest

from src.graph import grammars
from src.inference import llm


def test_deterministic_json_prefix_extracts_known_grammars():
    assert grammars.deterministic_json_prefix(grammars.ACTION_GRAMMAR) == '{"action":"'
    assert grammars.deterministic_json_prefix(grammars.NAVIGATE_ONLY_GRAMMAR) == '{"action":"navigate","url":"'
    assert grammars.deterministic_json_prefix(grammars.AUTOMATION_STEPS_GRAMMAR) == '{"steps":['
    assert grammars.deterministic_json_prefix(grammars.REFLECT_GRAMMAR) == '{"step_complete":'
    assert grammars.deterministic_json_prefix(grammars.SKILL_ROUTE_GRAMMAR) == '{"skill":'
    assert grammars.deterministic_json_prefix(grammars.GENERIC_JSON_OBJECT_GRAMMAR) == "{"
    assert grammars.deterministic_json_prefix(None) == ""


def test_mlx_prefix_cache_aligns_and_fast_forwards(monkeypatch: pytest.MonkeyPatch):
    prompts_seen: list[str] = []
    trim_calls: list[int] = []
    new_caches = []

    class FakeTok:
        def encode(self, text: str) -> list[int]:
            return [ord(c) for c in text]

        def decode(self, toks: list[int]) -> str:
            return "".join(chr(t) for t in toks)

    fake_cache_mod = types.ModuleType("mlx_lm.models.cache")

    def fake_make_prompt_cache(model):
        obj = object()
        new_caches.append(obj)
        return obj

    def fake_trim_prompt_cache(cache, n):
        trim_calls.append(n)

    fake_cache_mod.make_prompt_cache = fake_make_prompt_cache
    fake_cache_mod.trim_prompt_cache = fake_trim_prompt_cache

    fake_mlx_lm = types.ModuleType("mlx_lm")

    def fake_generate(model, tokenizer, prompt: str, **kwargs):
        prompts_seen.append(prompt)
        return 'click","target":"[0]"}'

    fake_mlx_lm.generate = fake_generate
    fake_models_mod = types.ModuleType("mlx_lm.models")
    fake_models_mod.cache = fake_cache_mod

    monkeypatch.setitem(sys.modules, "mlx_lm", fake_mlx_lm)
    monkeypatch.setitem(sys.modules, "mlx_lm.models", fake_models_mod)
    monkeypatch.setitem(sys.modules, "mlx_lm.models.cache", fake_cache_mod)

    monkeypatch.setattr(llm, "_get_mlx_llm", lambda: (object(), FakeTok()))
    initial_cache = object()
    monkeypatch.setattr(llm, "_mlx_prompt_cache", {"prefix_tokens": None, "cache": initial_cache})

    # Turn 1: fast-forwards '{"action":"' and caches prefix tokens
    out1 = llm._call_llm_mlx(
        [{"role": "system", "content": "SYS"}, {"role": "user", "content": "T1"}],
        num_predict=64,
        temperature=0.0,
        json_format=False,
        grammar=grammars.ACTION_GRAMMAR,
    )
    assert out1 == '{"action":"click","target":"[0]"}'
    assert prompts_seen[0].endswith('{"action":"')

    # Turn 2 with shared prefix: trims diverging suffix and sends only the delta
    out2 = llm._call_llm_mlx(
        [{"role": "system", "content": "SYS"}, {"role": "user", "content": "T2"}],
        num_predict=64,
        temperature=0.0,
        json_format=False,
        grammar=grammars.ACTION_GRAMMAR,
    )
    assert out2 == '{"action":"click","target":"[0]"}'
    assert len(trim_calls) == 1
    assert prompts_seen[1] != prompts_seen[0]
    assert len(prompts_seen[1]) < len(prompts_seen[0])
