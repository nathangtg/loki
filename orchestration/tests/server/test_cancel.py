from __future__ import annotations

import threading

import src.server.handler as handler_mod


def test_post_cancel_signals_active_jobs_and_unblocks_questions(monkeypatch):
    stopped: list[bool] = []
    monkeypatch.setattr(handler_mod, "stop_system_speech", lambda: stopped.append(True) or True)
    monkeypatch.setattr(handler_mod, "job_cancel_events", {})
    monkeypatch.setattr(handler_mod, "job_events", {})
    monkeypatch.setattr(handler_mod, "jobs", {})

    cancel_ev = threading.Event()
    ask_ev = threading.Event()
    job_id = "cancel-test-job"

    with handler_mod.jobs_lock:
        handler_mod.job_cancel_events[job_id] = cancel_ev
        handler_mod.job_events[job_id] = ask_ev
        handler_mod.jobs[job_id] = {"status": "running", "question": "Proceed?", "messages": []}

    responses: list[tuple[int, dict]] = []
    h = object.__new__(handler_mod.LokiHandler)
    h._respond = lambda code, payload: responses.append((code, payload))  # type: ignore[method-assign]
    h._handle_cancel()

    assert stopped == [True]
    assert cancel_ev.is_set()
    assert ask_ev.is_set()
    assert responses == [(200, {"status": "ok", "cancelled": 1})]
