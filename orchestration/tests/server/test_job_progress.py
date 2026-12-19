import secrets
import threading
from concurrent.futures import ThreadPoolExecutor

from scripts.benchmarks.benchmark_http import _request, _serve
from src.server import handler, pipeline


def test_cursor_poll_returns_progress_while_the_job_is_still_running(monkeypatch):
    at_wait = threading.Event()
    report_progress = threading.Event()
    finish = threading.Event()
    original_wait = handler.job_progress.wait

    def observed_wait(timeout=None):
        at_wait.set()
        return original_wait(timeout)

    def run(_command, *, on_message, **_):
        if report_progress.wait(3):
            on_message("thinking", "Fixture progress")
        finish.wait(3)
        return {"status": "ok", "message": "Fixture result"}

    monkeypatch.setattr(handler.job_progress, "wait", observed_wait)
    monkeypatch.setattr(pipeline, "run_pipeline", run)
    monkeypatch.setattr(handler, "stop_system_speech", lambda: None)
    token = secrets.token_hex(32)

    with _serve(token) as port, ThreadPoolExecutor(max_workers=1) as executor:
        accepted = _request(port, token, "POST", "/assist", b'{"command":"fixture"}', "application/json")
        path = f"/result/{accepted['job_id']}"
        try:
            read = executor.submit(_request, port, token, "GET", f"{path}?after=0&wait_ms=2000")
            assert at_wait.wait(1)
            report_progress.set()
            update = read.result(timeout=1)
            assert update["status"] == "running"
            assert update["messages"] == [{"type": "thinking", "content": "Fixture progress"}]
        finally:
            finish.set()
            report_progress.set()

        done = _request(port, token, "GET", f"{path}?after=1&wait_ms=2000")
        assert done["status"] == "done"
        assert done["result"]["message"] == "Fixture result"


def test_prune_old_jobs_removes_stale_done_jobs(monkeypatch):
    with handler.jobs_lock:
        handler.jobs.clear()
        handler.job_done_events.clear()
        handler.job_cancel_events.clear()
        handler.job_events.clear()
        handler.jobs["stale"] = {"status": "done", "started_at": 0.0}
        handler.jobs["fresh"] = {"status": "done", "started_at": 10_000.0}
        handler.jobs["running"] = {"status": "running", "started_at": 0.0}
        handler.job_done_events["stale"] = threading.Event()
        handler.job_done_events["fresh"] = threading.Event()

    monkeypatch.setattr(handler.time, "monotonic", lambda: 10_000.0)
    try:
        handler._prune_old_jobs()
        with handler.jobs_lock:
            assert "stale" not in handler.jobs
            assert "fresh" in handler.jobs
            assert "running" in handler.jobs
            assert "stale" not in handler.job_done_events
            assert "fresh" in handler.job_done_events
    finally:
        with handler.jobs_lock:
            handler.jobs.clear()
            handler.job_done_events.clear()
            handler.job_cancel_events.clear()
            handler.job_events.clear()
