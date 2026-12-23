from __future__ import annotations

from src.memory import SessionMemory
from src.server.handler import LokiHandler


def test_post_context_reset_clears_short_term_context_and_keeps_logins():
    mem = SessionMemory()
    mem.reset_context()
    mem.logged_in["portal.example.com"] = "confirmed"
    mem.record_action("safari", "search_web", "Doctor Strange", "Pulled up results")
    mem.record_turn("search Doctor Strange", "ok", "Pulled up results")

    assert mem.get_fresh_context().get("current_app") == "Safari"
    assert mem.recent_turns

    captured: dict = {}
    handler = LokiHandler.__new__(LokiHandler)
    handler._respond = lambda code, data: captured.update(code=code, data=data)  # type: ignore[method-assign]
    handler._handle_context_reset()

    assert captured == {"code": 200, "data": {"status": "ok"}}
    assert mem.get_fresh_context() == {}
    assert mem.recent_turns == []
    assert mem.logged_in["portal.example.com"] == "confirmed"
