from __future__ import annotations

import src.graph.nodes.act as act_mod
import src.graph.nodes.observe as observe_mod
from src.tools.utils.cgevent_poster import (
    CGEventPoster,
    WindowEntry,
    execution_mode,
    find_blocking_window,
    find_target_window_id,
    resolve_key_combo,
)


def test_execution_mode_defaults_to_background_and_supports_drive(monkeypatch):
    monkeypatch.delenv("LOKI_EXECUTION_MODE", raising=False)
    assert execution_mode() == "background"

    monkeypatch.setenv("LOKI_EXECUTION_MODE", "drive")
    assert execution_mode() == "drive"

    monkeypatch.setenv("LOKI_EXECUTION_MODE", "anything-else")
    assert execution_mode() == "background"


def test_resolve_key_combo():
    code, flags = resolve_key_combo("cmd+shift+t")
    assert code == 17
    assert flags == (0x00100000 | 0x00020000)


def test_carbon_keycode_lookup_is_cached(monkeypatch):
    import src.tools.utils.cgevent_poster as cp

    calls = []
    monkeypatch.setattr(cp, "_carbon_keycode_for_char_uncached", lambda ch: calls.append(ch) or 42)
    monkeypatch.setattr(cp.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(cp, "_CHAR_KEYCODE_CACHE", {})

    assert cp._carbon_keycode_for_char("a") == 42
    assert cp._carbon_keycode_for_char("a") == 42
    assert calls == ["a"]

    code_ret, flags_ret = resolve_key_combo("return")
    assert code_ret == 36
    assert flags_ret == 0

    code_bad, _ = resolve_key_combo("cmd+nonexistent_key")
    assert code_bad is None


def test_find_target_window_id_prefers_containing_layer0_window():
    windows = [
        WindowEntry(10, 100, "Safari", layer=3, x=0, y=0, width=800, height=600, alpha=1.0),
        WindowEntry(11, 100, "Safari", layer=0, x=0, y=0, width=500, height=500, alpha=0.0),
        WindowEntry(12, 100, "Safari", layer=0, x=0, y=0, width=400, height=400, alpha=1.0),
        WindowEntry(13, 100, "Safari", layer=0, x=500, y=0, width=400, height=400, alpha=1.0),
    ]
    assert find_target_window_id(windows, 100, 600, 100) == 13
    # Falls back to first visible layer-0 window if point is outside all bounds
    assert find_target_window_id(windows, 100, 1500, 1500) == 12
    assert find_target_window_id(windows, 999, 100, 100) is None


def test_find_blocking_window_detects_occlusion_and_ignores_own_pid():
    windows = [
        # LOKI overlay on top (excluded)
        WindowEntry(1, 555, "Loki", layer=25, x=0, y=0, width=1000, height=1000, alpha=1.0),
        # Invisible window on top (ignored)
        WindowEntry(2, 200, "Ghost", layer=0, x=0, y=0, width=1000, height=1000, alpha=0.0),
        # Slack notification covering (100, 100)
        WindowEntry(3, 201, "Slack", layer=0, x=50, y=50, width=200, height=200, alpha=1.0),
        # Target app Notes underneath
        WindowEntry(4, 300, "Notes", layer=0, x=0, y=0, width=800, height=800, alpha=1.0),
    ]
    blocker = find_blocking_window(windows, 300, 100, 100, exclude_pids=frozenset({555}))
    assert blocker is not None
    assert blocker.owner_name == "Slack"

    # Unobstructed region of Notes
    assert find_blocking_window(windows, 300, 500, 500, exclude_pids=frozenset({555})) is None

    # Point outside all windows
    gap = find_blocking_window(windows, 300, 950, 950, exclude_pids=frozenset({555}))
    assert gap is not None and gap.owner_name == ""


def test_drive_mode_click_refuses_occluded_target(monkeypatch):
    monkeypatch.setattr("src.tools.utils.cgevent_poster.platform.system", lambda: "Darwin")
    monkeypatch.setattr(
        "src.tools.utils.cgevent_poster.list_on_screen_windows",
        lambda: [
            WindowEntry(3, 201, "Slack", layer=0, x=0, y=0, width=300, height=300, alpha=1.0),
            WindowEntry(4, 300, "Notes", layer=0, x=0, y=0, width=800, height=800, alpha=1.0),
        ],
    )
    res = CGEventPoster().click(100, 100, target_pid=300, mode="drive")
    assert not res.ok
    assert res.error.startswith("off_target_window")
    assert "Slack" in res.error


def test_background_mode_skips_activate_app_in_observe_and_act(monkeypatch):
    activated: list[str] = []
    found: list[str] = []
    monkeypatch.setattr(observe_mod, "activate_app", lambda name, **k: activated.append(name) or 42)
    monkeypatch.setattr(observe_mod, "find_app_pid", lambda name: found.append(name) or 42)
    monkeypatch.setattr(act_mod, "activate_app", lambda name, **k: activated.append(name) or 42)

    monkeypatch.setenv("LOKI_EXECUTION_MODE", "background")
    assert observe_mod._activate_and_get_pid("Notes") == 42
    act_mod._ensure_app_focused({"_opened_app_name": "Notes"})
    assert found == ["Notes"]
    assert activated == []

    monkeypatch.setenv("LOKI_EXECUTION_MODE", "drive")
    assert observe_mod._activate_and_get_pid("Notes") == 42
    act_mod._ensure_app_focused({"_opened_app_name": "Notes"})
    assert activated == ["Notes", "Notes"]


def test_background_cmd_a_uses_verified_ax_select_all(monkeypatch):
    called: list[int] = []
    monkeypatch.setattr("src.tools.utils.cgevent_poster.platform.system", lambda: "Darwin")
    monkeypatch.setattr(
        "src.tools.utils.cgevent_poster.ax_select_all_focused",
        lambda pid: (called.append(pid) or True, "ax-select-all"),
    )
    res = CGEventPoster().key_combo("cmd+a", target_pid=777, mode="background")
    assert res.ok
    assert res.via == "ax-select-all"
    assert called == [777]


def test_resolve_key_combo_uses_layout_mapper_when_available(monkeypatch):
    monkeypatch.setattr(
        "src.tools.utils.cgevent_poster._carbon_keycode_for_char",
        lambda ch: 12 if ch == "a" else None,  # AZERTY 'a' sits at ANSI 'q' (12)
    )
    code, flags = resolve_key_combo("cmd+a", use_layout=True)
    assert code == 12
    assert flags == 0x00100000
