from __future__ import annotations

import http.client
import io
import json
import re
import secrets
import threading
import time
import wave
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import patch

from src.graph import instant, runner
from src.inference.telemetry import RunTrace, last_run, summarize
from src.knowledge.app_knowledge import AppKnowledge
from src.runtime_policy import strict_offline
from src.server import handler
from src.server import pipeline

_CASES = ("text_action", "batch_audio_action", "text_answer", "cancel", "instant_calculator")
_ACTION_CASES = frozenset({"text_action", "batch_audio_action", "instant_calculator"})
_INSTANT_GOAL = "Open Calculator"
_POLL_WAIT_MS = 400
_RESUBMIT_DELAY_S = 0.05
_CASE_TIMEOUT_S = 5
_ANSWER = "The fixture is ready."
_LOCAL_CASES = {
    "apps_list": "What apps do I have installed?",
    "chat_math": "What is the sum of 21 and 21? Give the numeric result.",
    "chat_units": "How many minutes are in three hours? Give only the number.",
    "chat_capital": "What is the capital of Japan? Give only the city name.",
    "chat_translation": "Translate 'good morning' into Spanish. Give only the translation.",
    "chat_explanation": "In one sentence, explain why the sky looks blue. Mention light scattering.",
}
_CHAT_EXPECTED = {
    "chat_math": ("42", "the sum of 21 and 21 is 42", "21 plus 21 equals 42", "21 + 21 = 42"),
    "chat_units": ("180",),
    "chat_capital": ("tokyo",),
    "chat_translation": ("buenos d\u00edas", "buenos dias"),
}


def _wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        file.writeframes(bytes(3200))
    return buffer.getvalue()


def _request(port: int, token: str, method: str, path: str, body: bytes | None = None, mime: str = "") -> dict:
    headers = {"X-Loki-Client-TTS": "1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if mime:
        headers["Content-Type"] = mime
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=_CASE_TIMEOUT_S)) as conn:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        result = json.load(response)
        if response.status >= 400:
            raise RuntimeError("Fixture HTTP request failed")
        return result


@dataclass
class _Fixture:
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _value: int = 0
    _posted_at: float | None = None
    _cancelled_at: float | None = None
    started: threading.Event = field(default_factory=threading.Event)

    def reset(self) -> None:
        with self._lock:
            self._value, self._posted_at, self._cancelled_at = 0, None, None
            self.started.clear()

    def snapshot(self) -> tuple[int, float | None, float | None]:
        with self._lock:
            return self._value, self._posted_at, self._cancelled_at

    def post_action(self) -> None:
        with self._lock:
            self._posted_at = time.perf_counter()
            self._value += 1

    def run(self, case: str, *, on_step, on_message, ask_user, cancel_event) -> dict:
        if case == _INSTANT_GOAL:
            return runner.run_graph(case, on_step, on_message, ask_user, cancel_event)
        on_message("thinking", "Running fixture")
        self.started.set()
        if case == "cancel":
            if not cancel_event.wait(_CASE_TIMEOUT_S):
                return {"status": "error", "message": "Fixture cancellation timed out."}
            with self._lock:
                self._cancelled_at = time.perf_counter()
            return {"status": "cancelled", "message": "Cancelled."}
        if case in ("text_action", "batch_audio_action"):
            self.post_action()
            on_step("increment", "fixture", "posted")
        return {"status": "ok", "message": _ANSWER}


def _run_case(port: int, token: str, fixture: _Fixture, case: str) -> dict:
    fixture.reset()
    command = _INSTANT_GOAL if case == "instant_calculator" else case
    body = _wav() if case == "batch_audio_action" else json.dumps({"command": command}).encode()
    submit_at = time.perf_counter()
    marks = {}
    cancel_at = None
    if case == "batch_audio_action":
        accepted = _request(port, token, "POST", "/assist/audio", body, "audio/wav")
        if accepted.get("transcription") != case:
            raise RuntimeError("Unexpected fixture transcript")
        marks["final_transcript_ms"] = (time.perf_counter() - submit_at) * 1000
    else:
        accepted = _request(port, token, "POST", "/assist", body, "application/json")
    marks["accepted_ms"] = (time.perf_counter() - submit_at) * 1000

    if case == "cancel":
        if not fixture.started.wait(_CASE_TIMEOUT_S):
            raise TimeoutError("Fixture did not enter the running state")
        cancel_at = time.perf_counter()
        _request(port, token, "POST", "/cancel")
        marks["cancel_ack_ms"] = (time.perf_counter() - cancel_at) * 1000

    status = "timeout"
    verified = False
    value: int | None = None
    llm_calls = None
    while time.perf_counter() - submit_at < _CASE_TIMEOUT_S:
        job = _request(port, token, "GET", f"/result/{accepted['job_id']}?wait_ms={_POLL_WAIT_MS}")
        value, posted_at, cancelled_at = fixture.snapshot()
        now = time.perf_counter()
        elapsed = (now - submit_at) * 1000
        result = job.get("result") or {}
        if any(m.get("type") != "transcription" for m in job["messages"]):
            marks.setdefault("first_client_feedback_ms", elapsed)
        if posted_at is not None:
            marks["first_action_posted_ms"] = (posted_at - submit_at) * 1000
        if value == 1 and case in _ACTION_CASES:
            marks.setdefault("verified_result_ms", elapsed)
        if cancel_at is not None and cancelled_at is not None:
            marks["cancel_observed_ms"] = (cancelled_at - cancel_at) * 1000
        if job["status"] != "running":
            marks["completion_ms"] = elapsed
            status = result.get("status", job["status"])
            expected_reply = "Opened Calculator." if case == "instant_calculator" else _ANSWER
            if case != "cancel" and result.get("message") == expected_reply:
                marks["first_text_reply_ms"] = elapsed
            if case == "cancel":
                verified = status == "cancelled" and value == 0 and cancelled_at is not None
            elif case == "text_answer":
                verified = status == "ok" and value == 0 and "first_text_reply_ms" in marks
            else:
                verified = status == "ok" and "verified_result_ms" in marks
            if case == "instant_calculator":
                trace = last_run()
                if trace is not None and trace.goal == _INSTANT_GOAL:
                    llm_calls = len(trace.llm_calls)
                verified = (
                    verified and value == 1 and "first_text_reply_ms" in marks
                    and llm_calls == 0 and trace is not None and "instant_command" in trace.stage_seconds()
                )
            break
        time.sleep(_RESUBMIT_DELAY_S)
    row = {"status": status, "verified": verified, "clocks_ms": marks}
    if case == "instant_calculator":
        row["llm_calls"] = llm_calls
    return row


def _summarize(runs: list[dict]) -> dict:
    names = sorted({name for run in runs for name in run["clocks_ms"]})
    clocks = {}
    for name in names:
        samples = [run["clocks_ms"][name] for run in runs if name in run["clocks_ms"]]
        p50, p95 = summarize(samples)
        clocks[name] = {"p50": p50, "p95": p95, "samples": len(samples)}
    return {"runs": len(runs), "verified": sum(run["verified"] for run in runs), "clocks_ms": clocks}


@contextmanager
def _serve(token: str):
    with handler.LokiHTTPServer(0, token) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join(timeout=_CASE_TIMEOUT_S)


def run_http_benchmark(runs: int, only: set[str] | None = None) -> dict:
    if runs < 2 or (only and not only <= set(_CASES)):
        raise ValueError("Use at least two runs and select: " + ", ".join(_CASES))

    app = _Fixture()
    cases: dict[str, dict] = {}
    token = secrets.token_hex(32)

    def unexpected_route(*_args, **_kwargs):
        raise RuntimeError("The instant benchmark must not reach the planner or replay")

    # Benchmark-only substitutions: no real audio engine, model inference, speech, or desktop input.
    with (
        patch.multiple(
            handler, _transcribe_audio=lambda *_: ("batch_audio_action", None),
            stop_system_speech=lambda: None, get_poster=lambda: SimpleNamespace(release_all=lambda: None),
        ),
        patch.object(pipeline, "run_pipeline", app.run),
        patch.object(instant, "_open_calculator", app.post_action),
        patch.multiple(runner, build_loki_graph=unexpected_route, _replay_known_macro=unexpected_route),
    ):
        started = time.perf_counter()
        with _serve(token) as port:
            _request(port, "", "GET", "/health")
            http_ready_ms = (time.perf_counter() - started) * 1000
            for case in _CASES:
                if only and case not in only:
                    continue
                raw = []
                for index in range(runs):
                    try:
                        run = _run_case(port, token, app, case)
                    except (OSError, ValueError, RuntimeError, KeyError) as exc:
                        run = {"status": type(exc).__name__, "verified": False, "clocks_ms": {}}
                    raw.append({**run, "warmup_run": index == 0})
                cases[case] = {"summary": _summarize(raw[1:]), "raw": raw}
    return {
        "lane": "simulated_no_model_http",
        "start_reference": "client submission; batch WAV is synthetic; no microphone or Orb rendering measured",
        "audio_reply": "not measured",
        "http_ready_ms": http_ready_ms,
        "cases": cases,
    }


def _verified_local_reply(case: str, reply: str, expected_app: str) -> bool:
    if case == "apps_list":
        return bool(expected_app and expected_app in reply)
    normalized = reply.strip().casefold().rstrip(".!").strip()
    if case == "chat_explanation":
        return all(re.search(word, normalized) for word in (r"\bblue\b", r"\blight\b", r"\bscatter\w*\b")) and "." not in normalized
    return normalized.removeprefix("the answer is ") in _CHAT_EXPECTED[case]


def _add_inference_metrics(trace: RunTrace, marks: dict[str, float]) -> dict:
    calls = trace.llm_calls
    metrics = {"llm_calls": len(calls)}
    if calls:
        marks["llm_ms"] = sum(call.seconds for call in calls) * 1000
        for name in (
            "prefill_ms", "decode_ms", "prompt_tokens", "completion_tokens", "evaluated_prompt_tokens", "reused_tokens"
        ):
            values = [getattr(call, name) for call in calls]
            if all(value is not None for value in values):
                if name.endswith("_ms"):
                    marks[name] = sum(values)
                else:
                    metrics[name] = sum(values)
    return metrics


def _run_local_case(port: int, token: str, case: str, expected_app: str) -> dict:
    goal = _LOCAL_CASES[case]
    body = json.dumps({"command": goal}).encode()
    started = time.perf_counter()
    accepted = _request(port, token, "POST", "/assist", body, "application/json")
    marks = {"accepted_ms": (time.perf_counter() - started) * 1000}
    cursor = 0
    while time.perf_counter() - started < 120:
        job = _request(port, token, "GET", f"/result/{accepted['job_id']}?wait_ms={_POLL_WAIT_MS}&after={cursor}")
        elapsed = (time.perf_counter() - started) * 1000
        if job["messages"]:
            marks.setdefault("first_client_feedback_ms", elapsed)
        cursor = len(job["messages"])
        if job["status"] != "running":
            result = job.get("result") or {}
            reply = result.get("message") or ""
            if reply:
                marks["first_text_reply_ms"] = elapsed
            marks["completion_ms"] = elapsed
            trace = last_run()
            metrics = _add_inference_metrics(trace, marks) if trace and trace.goal == goal else {"llm_calls": None}
            return {
                "status": result.get("status", job["status"]),
                "verified": (
                    result.get("status") == "ok"
                    and _verified_local_reply(case, reply, expected_app)
                    and metrics["llm_calls"] == (0 if case == "apps_list" else 1)
                ),
                "clocks_ms": marks,
                **metrics,
            }
    return {"status": "timeout", "verified": False, "clocks_ms": marks}


def run_local_http_benchmark(runs: int, only: set[str] | None = None) -> dict:
    if not strict_offline():
        raise ValueError("Set LOKI_OFFLINE_STRICT=1 to benchmark the real local runtime.")
    if runs < 2 or (only and not only <= set(_LOCAL_CASES)):
        raise ValueError("Use at least two runs and select: " + ", ".join(_LOCAL_CASES))

    token = secrets.token_hex(32)
    selected = [case for case in _LOCAL_CASES if not only or case in only]
    raw = {case: [] for case in selected}
    started = time.perf_counter()
    with _serve(token) as port:
        _request(port, "", "GET", "/health")
        http_ready_ms = (time.perf_counter() - started) * 1000
        apps = AppKnowledge().get_canonical_names() if "apps_list" in selected else []
        for index in range(runs):
            for case in selected:
                try:
                    run = _run_local_case(port, token, case, apps[0] if apps else "")
                except (OSError, ValueError, RuntimeError, KeyError) as exc:
                    run = {"status": type(exc).__name__, "verified": False, "clocks_ms": {}}
                raw[case].append({**run, "warmup_run": index == 0})
                if run["status"] == "timeout":
                    break
            else:
                continue
            break
    return {
        "lane": "real_offline_http_read_only",
        "start_reference": "client submission; scenarios interleaved; first round is warm-up; no Orb rendering measured",
        "audio_reply": "not measured",
        "http_ready_ms": http_ready_ms,
        "cases": {case: {"summary": _summarize(rows[1:]), "raw": rows} for case, rows in raw.items()},
    }
