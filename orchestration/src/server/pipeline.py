from __future__ import annotations

import threading
import time
from typing import Any, Callable

from src.server.config import (
    LOGGER,
    MAX_MESSAGES_PER_JOB,
    MAX_STEPS_PER_JOB,
    get_system_tts_adapter,
    job_cancel_events,
    job_done_events,
    job_events,
    jobs,
    jobs_lock,
    job_progress,
    pipeline_lock,
)
from src.server.job_store import append_bounded
from src.audio.tts.system import format_for_speech
from src.graph.runner import run_graph


def _speak_system_async(text: str, session_id: str, goal: str = "") -> None:
    segments = format_for_speech(text, goal=goal)
    if not segments:
        return

    def _runner() -> None:
        try:
            adapter = get_system_tts_adapter()
            if not adapter.is_loaded:
                adapter.load()
            for segment in segments:
                handle = adapter.synthesize(segment, session_id)
                handle.wait()
        except Exception as exc:
            LOGGER.debug("pipeline: system TTS playback stopped or failed: %s", type(exc).__name__)

    threading.Thread(
        target=_runner,
        daemon=True,
        name=f"loki-tts-{session_id[:8]}",
    ).start()


def stop_system_speech() -> bool:
    try:
        adapter = get_system_tts_adapter()
        if adapter.is_loaded:
            return adapter.cancel()
    except Exception as exc:
        LOGGER.debug("pipeline: stop_system_speech failed: %s", exc)
    return False


def run_pipeline(
    command: str,
    on_step: Callable[..., Any] | None = None,
    on_message: Callable[..., Any] | None = None,
    ask_user: Callable[..., Any] | None = None,
    ask_approval: Callable[..., Any] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    return run_graph(
        command,
        on_step=on_step,
        on_message=on_message,
        ask_user=ask_user,
        ask_approval=ask_approval,
        cancel_event=cancel_event,
    )


def run_pipeline_async(
    job_id: str,
    command: str,
    *,
    speak_response: bool = False,
    client_handles_tts: bool = False,
    cancel_event: threading.Event | None = None,
) -> None:
    def _on_step(action: str, target: str, result: str) -> None:
        with jobs_lock:
            job = jobs.get(job_id)
            if job is not None:
                append_bounded(
                    job["steps"],
                    {
                        "action": action,
                        "target": target[:80],
                        "result": result[:120],
                    },
                    MAX_STEPS_PER_JOB,
                )

    def _on_message(msg_type: str, content: str) -> None:
        if msg_type == "plan_status":
            try:
                import json

                payload = json.loads(content)
                if isinstance(payload, dict):
                    with jobs_lock:
                        job = jobs.get(job_id)
                        if job is not None:
                            job["plan"] = payload.get("steps") or []
                            job["step_statuses"] = payload.get("statuses") or []
                            job_progress.notify_all()
            except Exception:
                pass
            return
        with jobs_lock:
            job = jobs.get(job_id)
            if job is not None:
                append_bounded(
                    job["messages"],
                    {
                        "type": msg_type,
                        "content": content,
                    },
                    MAX_MESSAGES_PER_JOB,
                )
                job_progress.notify_all()

    def _ask_user(question: str) -> str:
        event = threading.Event()
        job_events[job_id] = event

        with jobs_lock:
            job = jobs.get(job_id)
            if job is not None:
                job["question"] = question
                append_bounded(job["messages"], {"type": "question", "content": question}, MAX_MESSAGES_PER_JOB)
                job_progress.notify_all()
            done_ev = job_done_events.get(job_id)
            if done_ev is not None:
                done_ev.set()

        LOGGER.info("Pipeline awaiting a reply")
        if not client_handles_tts:
            _speak_system_async(question, job_id)
        event.wait(timeout=120)
        if not client_handles_tts:
            stop_system_speech()

        with jobs_lock:
            job = jobs.get(job_id)
            answer = job.get("answer", "") if job else ""
            if job and answer:
                append_bounded(job["messages"], {"type": "answer", "content": answer}, MAX_MESSAGES_PER_JOB)

        job_events.pop(job_id, None)
        return answer

    def _ask_approval(approval: Any) -> dict[str, Any]:
        payload = approval.to_dict() if hasattr(approval, "to_dict") else dict(approval)
        approval_id = str(payload.get("id") or "")
        detail = str(payload.get("detail") or payload.get("action") or "Approval required")
        if cancel_event is not None and cancel_event.is_set():
            return {"approval_id": "", "approved": False}

        event = threading.Event()
        job_events[job_id] = event

        with jobs_lock:
            job = jobs.get(job_id)
            if job is not None:
                job["pending_approval"] = payload
                job["approval_response"] = None
                job["question"] = detail
                append_bounded(
                    job["messages"],
                    {"type": "approval", "content": detail, "approval": payload},
                    MAX_MESSAGES_PER_JOB,
                )
                job_progress.notify_all()
            done_ev = job_done_events.get(job_id)
            if done_ev is not None:
                done_ev.set()

        LOGGER.info("Pipeline awaiting structured approval %s", approval_id[:8])
        if not client_handles_tts:
            _speak_system_async(detail, job_id)
        event.wait(timeout=120)
        if not client_handles_tts:
            stop_system_speech()

        with jobs_lock:
            job = jobs.get(job_id)
            resp = job.get("approval_response") if job else None
            if job is not None:
                job["pending_approval"] = None
                job["approval_response"] = None
                job["question"] = None
                if isinstance(resp, dict) and resp.get("approval_id") == approval_id:
                    label = "Approved" if resp.get("approved") is True else "Cancelled"
                    append_bounded(job["messages"], {"type": "answer", "content": label}, MAX_MESSAGES_PER_JOB)

        job_events.pop(job_id, None)
        if cancel_event is not None and cancel_event.is_set():
            return {"approval_id": "", "approved": False}
        if isinstance(resp, dict) and resp.get("approval_id") == approval_id:
            return {"approval_id": approval_id, "approved": resp.get("approved") is True}
        return {"approval_id": "", "approved": False}

    with pipeline_lock:
        if cancel_event is None:
            with jobs_lock:
                cancel_event = job_cancel_events.get(job_id)
        try:
            result = run_pipeline(
                command,
                on_step=_on_step,
                on_message=_on_message,
                ask_user=_ask_user,
                ask_approval=_ask_approval,
                cancel_event=cancel_event,
            )
            if isinstance(result, dict):
                raw_msg = (result.get("message") or "").strip()
                spoken_segments = format_for_speech(raw_msg, goal=command) if raw_msg else []
                if spoken_segments:
                    result["spoken_message"] = " ".join(spoken_segments)
                    result["message"] = result["spoken_message"]
            with jobs_lock:
                jobs[job_id]["status"] = "done"
                jobs[job_id]["finished_at"] = time.time()
                jobs[job_id]["result"] = result
                jobs[job_id]["pending_approval"] = None
                jobs[job_id]["approval_response"] = None
                jobs[job_id]["question"] = None
                job_progress.notify_all()
                done_ev = job_done_events.get(job_id)
                if done_ev is not None:
                    done_ev.set()
            if speak_response and not client_handles_tts and not (cancel_event and cancel_event.is_set()):
                reply_msg = (result or {}).get("message", "") or ""
                if reply_msg.strip():
                    _speak_system_async(reply_msg, job_id, goal=command)
        except Exception:
            LOGGER.exception("Pipeline failed")
            with jobs_lock:
                jobs[job_id]["status"] = "error"
                jobs[job_id]["finished_at"] = time.time()
                jobs[job_id]["result"] = {"status": "error", "message": "Loki couldn't complete the command."}
                jobs[job_id]["pending_approval"] = None
                jobs[job_id]["approval_response"] = None
                jobs[job_id]["question"] = None
                job_progress.notify_all()
                done_ev = job_done_events.get(job_id)
                if done_ev is not None:
                    done_ev.set()
        finally:
            with jobs_lock:
                job_cancel_events.pop(job_id, None)
