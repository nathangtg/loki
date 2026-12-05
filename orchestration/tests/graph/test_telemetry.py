import json
from pathlib import Path

import pytest

from src.inference import llm, telemetry


def test_percentile_interpolates_and_handles_single_value():
    assert telemetry.percentile([1.0, 2.0, 3.0, 4.0], 0.5) == 2.5
    assert telemetry.percentile([7.0], 0.95) == 7.0
    assert telemetry.summarize([1.0, 2.0, 3.0]) == (2.0, pytest.approx(2.9))


def test_percentile_rejects_empty_input():
    with pytest.raises(ValueError):
        telemetry.percentile([], 0.5)


def test_run_collects_stages_and_sums_repeats():
    with telemetry.run("goal") as trace:
        with telemetry.stage("reason"):
            pass
        with telemetry.stage("reason"):
            pass
        with telemetry.stage("act"):
            pass
    assert [name for name, _ in trace.stages] == ["reason", "reason", "act"]
    assert set(trace.stage_seconds()) == {"reason", "act"}
    assert trace.total_seconds >= sum(s for _, s in trace.stages)
    assert trace.unaccounted_seconds() >= 0
    assert telemetry.last_run() is trace


def test_stage_without_active_run_does_not_fail():
    with telemetry.stage("orphan"):
        pass


def test_timed_node_returns_node_result_and_records_even_on_error():
    def ok(state):
        return {"seen": state["x"]}

    def boom(state):
        raise RuntimeError("bad")

    with telemetry.run("goal") as trace:
        assert telemetry.timed_node("ok", ok)({"x": 1}) == {"seen": 1}
        with pytest.raises(RuntimeError):
            telemetry.timed_node("boom", boom)({})
    assert [name for name, _ in trace.stages] == ["ok", "boom"]


def test_timed_node_keeps_function_name():
    def my_node(state):
        return {}

    assert telemetry.timed_node("n", my_node).__name__ == "my_node"


def test_record_llm_attaches_current_stage_and_tokens():
    with telemetry.run("goal") as trace:
        with telemetry.stage("plan"):
            telemetry.record_llm(
                0.5,
                {"prompt_tokens": 100, "completion_tokens": 25},
                perf={
                    "prefill_ms": 200.0,
                    "decode_ms": 250.0,
                    "evaluated_prompt_tokens": 40,
                    "reused_tokens": 60,
                },
            )
        telemetry.record_llm(0.1)
    first, second = trace.llm_calls
    assert (first.stage, first.prompt_tokens, first.completion_tokens) == ("plan", 100, 25)
    assert first.decode_tokens_per_second == 50.0
    assert first.engine_decode_tokens_per_second == pytest.approx(100.0)
    assert first.prefill_tokens_per_second == pytest.approx(200.0)
    assert first.cache_hit_ratio == pytest.approx(0.6)
    assert first.reused_tokens == 60
    assert second.stage == "" and second.prompt_tokens is None
    assert second.decode_tokens_per_second is None
    assert second.cache_hit_ratio is None


def test_call_llm_reports_usage_from_the_response(monkeypatch):
    class FakeLlama:
        def create_chat_completion(self, **kwargs):
            return {
                "choices": [{"message": {"content": " hi "}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 42, "completion_tokens": 3},
            }

    monkeypatch.setattr(llm, "LLM_BACKEND", "llamacpp")
    monkeypatch.setattr(llm, "_get_llm", lambda: FakeLlama())
    with telemetry.run("goal") as trace:
        with telemetry.stage("reason"):
            assert llm.call_llm("sys", "user") == "hi"
    (call,) = trace.llm_calls
    assert (call.stage, call.prompt_tokens, call.completion_tokens) == ("reason", 42, 3)


def test_benchmark_goal_list_is_valid():
    goals = json.loads((Path(__file__).resolve().parents[2] / "scripts" / "benchmarks" / "benchmark_goals.json").read_text())
    ids = [g["id"] for g in goals]
    assert len(ids) == len(set(ids))
    assert all(g["goal"].strip() and g["route"].strip() for g in goals)
