from scripts.benchmarks.benchmark_http import run_http_benchmark


def test_http_benchmark_observes_real_dispatch_with_fake_app_state():
    result = run_http_benchmark(2)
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
