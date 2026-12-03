from __future__ import annotations

import json
import sys
import types

import pytest

import src.tools.mapper_tools as mapper_mod


class _Memory:
    def __init__(self):
        self.records: list[tuple] = []

    def record_action(self, *args):
        self.records.append(args)


class _Mouse:
    def __init__(self):
        self.clicks: list[tuple[int, int]] = []
        self.fail_times = 0

    def click(self, x, y):
        if self.fail_times:
            self.fail_times -= 1
            raise RuntimeError("click failed")
        self.clicks.append((x, y))


def _el(text, x=200, y=300, **extra):
    return {"text": text, "center_x": x, "center_y": y, **extra}


@pytest.fixture
def env(monkeypatch, tmp_path):
    mouse = _Mouse()
    memory = _Memory()
    sleeps: list[float] = []
    screen = {"elements": []}
    monkeypatch.setitem(sys.modules, "pyautogui", types.SimpleNamespace(click=mouse.click))
    monkeypatch.setattr(mapper_mod, "_memory", memory)
    monkeypatch.setattr(mapper_mod, "load_screen_map", lambda: screen)
    monkeypatch.setattr(mapper_mod, "CALIBRATION_PATH", tmp_path / "calibration.json")
    monkeypatch.setattr(mapper_mod.time, "sleep", lambda s: sleeps.append(s))
    return types.SimpleNamespace(mouse=mouse, memory=memory, screen=screen, sleeps=sleeps, tmp=tmp_path)


def _run(label):
    return mapper_mod.ClickByLabelTool()._run(label)


def test_empty_label_and_missing_map_are_errors(env, monkeypatch):
    assert _run("   ") == "Error: label must be non-empty."
    assert _run("Save").startswith("Error: no screen map available or map is empty")

    def broken():
        raise RuntimeError("corrupt map")

    monkeypatch.setattr(mapper_mod, "load_screen_map", broken)
    assert _run("Save") == "Error: corrupt map"


def test_exact_match_clicks_the_centre_and_records_it(env):
    env.screen["elements"] = [_el("Cancel", 100, 400), _el("Save", 250, 320, confidence=0.9)]
    assert _run("save") == "Clicked 'Save' at (250, 320). Confidence: 0.9"
    assert env.mouse.clicks == [(250, 320)]
    assert env.memory.records == [("native", "ClickByLabelTool", "Save", "Clicked 'Save' at (250, 320). Confidence: 0.9")]


def test_result_reports_missing_confidence(env):
    env.screen["elements"] = [_el("Save")]
    assert _run("Save").endswith("Confidence: N/A")


def test_exact_match_wins_over_substring_and_is_not_offset(env):
    env.screen["elements"] = [_el("Save As", 500, 300, box_x=400, width=200), _el("Save", 150, 350)]
    assert "(150, 350)" in _run("Save")


def test_closest_substring_match_is_clicked_at_the_label_position(env):
    env.screen["elements"] = [
        _el("Please click Save here now", 300, 300, box_x=100, width=260),
        _el("Save now", 700, 300, box_x=640, width=80),
    ]
    # "Save now" is the shortest superstring, and "Save" starts at its first character: 640 + 0..4 chars of 10 px.
    assert _run("Save") == "Clicked 'Save now' at (660, 300). Confidence: N/A"


def test_substring_click_point_moves_to_the_middle_of_the_matched_text(env):
    env.screen["elements"] = [_el("Open the Save dialog", 300, 300, box_x=100, width=200)]
    # 20 characters in 200 px is 10 px each; "Save" spans characters 9..13, so 100 + 90..130 gives 210.
    assert "(210, 300)" in _run("Save")


def test_content_elements_are_preferred_over_inputs_and_the_top_bar(env):
    env.screen["elements"] = [
        _el("Search Save", 100, 50),
        _el("Save", 200, 300, role="AXTextField"),
        _el("Save", 400, 500, role="AXButton"),
    ]
    assert "(400, 500)" in _run("Save")


def test_a_lone_top_bar_match_is_swapped_for_overlapping_content_text(env):
    env.screen["elements"] = [_el("Save", 100, 40), _el("Save changes", 300, 500, box_x=250, width=120)]
    assert "'Save changes'" in _run("Save")


def test_semantic_match_is_the_fallback(env):
    env.screen["elements"] = [_el("Save", 220, 330), _el("Quit", 10, 500)]
    assert "Clicked 'Save'" in _run("Safe")


def test_no_match_lists_the_available_labels(env):
    env.screen["elements"] = [_el(f"item{i:02d}") for i in range(35)]
    out = _run("zzz")
    assert out.startswith("No element matching 'zzz' found in the screen map. Available labels (first 30): ['item00'")
    assert "item29" in out and "item30" not in out


def test_calibration_offset_is_applied_and_bad_files_are_ignored(env):
    env.screen["elements"] = [_el("Save", 200, 300)]
    cal = env.tmp / "calibration.json"
    cal.write_text(json.dumps({"offset_x": 5, "offset_y": -3}))
    assert "(205, 297)" in _run("Save")
    cal.write_text("not json")
    assert "(200, 300)" in _run("Save")


def test_negative_coordinates_are_rejected(env):
    env.screen["elements"] = [_el("Save", -10, 300)]
    assert _run("Save").startswith("Error: bad coordinates for 'Save' — Coordinates must be non-negative")


def test_missing_pyautogui_is_reported(env, monkeypatch):
    env.screen["elements"] = [_el("Save")]
    monkeypatch.setitem(sys.modules, "pyautogui", None)
    assert _run("Save") == "Error: pyautogui is not installed."


def test_click_is_retried_then_gives_up(env):
    env.screen["elements"] = [_el("Save")]
    env.mouse.fail_times = 2
    assert _run("Save").startswith("Clicked 'Save'")
    assert env.sleeps == [mapper_mod.CLICK_RETRY_DELAY] * 2

    env.sleeps.clear()
    env.mouse.fail_times = 99
    assert _run("Save") == f"Error after {mapper_mod.MAX_CLICK_RETRIES} attempts: click failed"
    assert len(env.sleeps) == mapper_mod.MAX_CLICK_RETRIES - 1
