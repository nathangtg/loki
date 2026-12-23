from __future__ import annotations

import threading
import pytest

from src.graph.nodes import act as act_mod
from src.graph.safety_gate import evaluate_action, make_approval_request
from src.server import config as server_config
from src.server.handler import LokiHandler
from src.voice.exceptions import VoiceInvalidStateError
from src.voice.session import VoiceSession, VoiceSessionHandles, VoiceSessionState


def _call_reply_handler(job_id: str, payload: dict) -> tuple[int, dict]:
    import io
    import json

    raw = json.dumps(payload).encode("utf-8")
    handler = LokiHandler.__new__(LokiHandler)
    handler.path = f"/reply/{job_id}"
    handler.headers = {"Content-Length": str(len(raw))}
    handler.rfile = io.BytesIO(raw)
    captured: dict = {}

    def _respond(code: int, data: dict) -> None:
        captured["code"] = code
        captured["data"] = data

    handler._respond = _respond  # type: ignore[method-assign]
    handler._handle_reply()
    return captured["code"], captured["data"]


def test_gate_verdict_includes_typed_approval_request():
    v = evaluate_action(
        "click",
        {"selector": "[01]"},
        resolved_label="Envoyer",
        element_snapshot={"role": "AXButton", "label": "Envoyer", "layer": ""},
        target_app="Mail",
        confirm_enabled=True,
    )
    assert v.decision == "confirm"
    assert v.approval is not None
    d = v.approval.to_dict()
    assert len(d["id"]) == 32
    assert d["action_kind"] == "click"
    assert d["target_app"] == "Mail"
    assert d["reversible"] == "no"
    assert "Envoyer" in d["detail"]
    assert d["confirm_label"]


def test_act_node_requires_matching_approval_id(monkeypatch):
    monkeypatch.setattr(act_mod, "get_native_tools", lambda: {})

    # Mismatched approval_id is rejected even if approved=True
    out_mismatch = act_mod.act_node(
        {
            "next_action": {"action": "click", "selector": "[00]"},
            "history": [],
            "screen_elements": "[00] <button> Delete",
            "_element_snapshots": {"0": {"role": "AXButton", "label": "Delete", "layer": ""}},
            "_opened_app_name": "Mail",
            "ask_approval": lambda req: {"approval_id": "wrong-id", "approved": True},
        }
    )
    assert "Cancelled by user" in out_mismatch["history"][-1]["result"]

    # Matching approval_id with approved=True allows the action gate to pass
    seen: list[str] = []

    def _approve(req):
        seen.append(req.id)
        return {"approval_id": req.id, "approved": True}

    blocked = act_mod.check_safety_gate(
        "click",
        {"action": "click", "selector": "[00]"},
        {
            "screen_elements": "[00] <button> Delete",
            "_element_snapshots": {"0": {"role": "AXButton", "label": "Delete", "layer": ""}},
            "_opened_app_name": "Mail",
            "ask_approval": _approve,
        },
    )
    assert blocked is None
    assert len(seen) == 1

    # Cancelled event invalidates approval even if approved=True
    ev = threading.Event()
    ev.set()
    blocked_cancel = act_mod.check_safety_gate(
        "click",
        {"action": "click", "selector": "[00]"},
        {
            "screen_elements": "[00] <button> Delete",
            "_element_snapshots": {"0": {"role": "AXButton", "label": "Delete", "layer": ""}},
            "_opened_app_name": "Mail",
            "cancel_event": ev,
            "ask_approval": _approve,
        },
    )
    assert blocked_cancel is not None and "Cancelled by user" in blocked_cancel


def test_http_reply_validates_approval_id_and_rejects_stale_with_409():
    job_id = "approval-test-job"
    approval = make_approval_request(
        action="Send email",
        action_kind="click",
        target_app="Mail",
        item="alice@example.com",
        reversible="no",
        detail='Clicking "Send" in Mail.',
        confirm_label="Send email",
    )
    ev = threading.Event()
    with server_config.jobs_lock:
        server_config.job_events[job_id] = ev
        server_config.jobs[job_id] = {
            "status": "running",
            "result": None,
            "steps": [],
            "messages": [],
            "question": approval.detail,
            "pending_approval": approval.to_dict(),
            "approval_response": None,
        }
    try:
        # Plain text reply cannot bypass structured approval
        code, data = _call_reply_handler(job_id, {"reply": "yes"})
        assert code == 409
        assert data["code"] == "approval.id_required"

        # Wrong approval_id rejected with 409
        code, data = _call_reply_handler(job_id, {"approval_id": "stale-id", "approved": True})
        assert code == 409
        assert data["code"] == "approval.expired"
        assert not ev.is_set()

        # Matching approval_id accepted and wakes worker
        code, data = _call_reply_handler(job_id, {"approval_id": approval.id, "approved": True})
        assert code == 200
        assert data["approved"] is True
        assert ev.is_set()

        # Replaying the same approval_id is rejected with 409
        code, data = _call_reply_handler(job_id, {"approval_id": approval.id, "approved": True})
        assert code == 409
        assert data["code"] == "approval.expired"
    finally:
        with server_config.jobs_lock:
            server_config.jobs.pop(job_id, None)
            server_config.job_events.pop(job_id, None)


def test_voice_session_approval_id_scoping_and_cancel_expiry():
    handles = VoiceSessionHandles(
        stt_engine=None,  # type: ignore[arg-type]
        tts_adapter=None,  # type: ignore[arg-type]
        run_pipeline=lambda *a, **kw: {"status": "ok", "message": "done"},
        pipeline_lock=threading.Lock(),
    )
    session = VoiceSession(
        "a" * 32,
        handles,
        activation_source="push_to_talk",
        client_handles_tts=True,
        text_only=True,
    )
    approval = make_approval_request(
        action="Delete file",
        action_kind="click",
        target_app="Finder",
        item="draft.txt",
        reversible="no",
        detail='Clicking "Delete" in Finder.',
        confirm_label="Delete file",
    )
    result_box: dict = {}

    def _wait():
        result_box["resp"] = session._ask_approval(approval)

    t = threading.Thread(target=_wait, daemon=True)
    t.start()

    # Wait until awaiting reply
    _state, events, _, _ = session.poll_update(0, 1.0)
    assert any(e.type == "approval" and e.data["approval"]["id"] == approval.id for e in events)

    # Wrong approval_id raises 409-equivalent VoiceInvalidStateError
    with pytest.raises(VoiceInvalidStateError):
        session.submit_reply(approval_id="wrong", approved=True)

    # Plain reply cannot approve
    with pytest.raises(VoiceInvalidStateError):
        session.submit_reply("yes")

    # Cancel expires the approval immediately
    session.cancel("user_cancelled")
    t.join(timeout=2.0)
    assert session.state == VoiceSessionState.CANCELLED
    assert result_box["resp"]["approved"] is False
    assert result_box["resp"]["approval_id"] == ""
