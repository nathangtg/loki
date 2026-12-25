from scripts.benchmarks import benchmark_http
from src.inference.telemetry import LlmCall, RunTrace


def test_http_benchmark_observes_real_dispatch_with_fake_app_state():
    result = benchmark_http.run_http_benchmark(2)
    rows = result["cases"]
    for data in rows.values():
        assert data["summary"]["verified"] == 1
        assert data["summary"]["runs"] == 1
        assert data["raw"][0]["warmup_run"]
        assert not data["raw"][1]["warmup_run"]
    action = rows["batch_audio_action"]["raw"][1]["clocks_ms"]
    assert action["accepted_ms"] >= action["final_transcript_ms"]
    assert action["completion_ms"] >= action["verified_result_ms"] >= action["first_action_posted_ms"]
    cancel = rows["cancel"]["raw"][1]["clocks_ms"]
    assert cancel["cancel_ack_ms"] >= 0
    assert cancel["cancel_observed_ms"] >= 0
    instant = rows["instant_calculator"]["raw"][1]
    assert instant["llm_calls"] == 0
    assert instant["clocks_ms"]["completion_ms"] >= instant["clocks_ms"]["first_action_posted_ms"]


def test_local_benchmark_interleaves_goals_and_excludes_first_round(monkeypatch):
    order = []

    def sample(_port, _token, case, _expected_app):
        order.append(case)
        return {"status": "ok", "verified": True, "clocks_ms": {"completion_ms": len(order)}}

    monkeypatch.setattr(benchmark_http, "strict_offline", lambda: True)
    monkeypatch.setattr(benchmark_http, "_run_local_case", sample)
    report = benchmark_http.run_local_http_benchmark(3, {"chat_math", "chat_units"})
    assert order == ["chat_math", "chat_units"] * 3
    math = report["cases"]["chat_math"]
    assert math["summary"]["clocks_ms"]["completion_ms"]["p50"] == 4
    assert math["summary"]["verified"] == 2


def test_local_benchmark_does_not_accept_wrong_answers_that_contain_the_expected_number():
    assert benchmark_http._verified_local_reply("chat_units", "180.", "")
    assert not benchmark_http._verified_local_reply("chat_units", "180 is wrong; the answer is 300.", "")


def test_local_benchmark_reports_zero_reuse_but_omits_unavailable_reuse():
    call = LlmCall(stage="plan", seconds=0.5, prompt_tokens=30, evaluated_prompt_tokens=30, reused_tokens=0)
    trace = RunTrace(goal="fixture", llm_calls=[call])
    assert benchmark_http._add_inference_metrics(trace, {})["reused_tokens"] == 0

    call.reused_tokens = None
    assert "reused_tokens" not in benchmark_http._add_inference_metrics(trace, {})
