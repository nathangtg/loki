from __future__ import annotations

import subprocess

import pytest

import src.skills.system_control_skill as sys_mod


def test_wifi_matcher_routes_on_and_off_directly():
    assert sys_mod._match_system_control_goal("Turn off my Wi-Fi") == ("set_wifi", {"state": "off"})
    assert sys_mod._match_system_control_goal("disable wifi") == ("set_wifi", {"state": "off"})
    assert sys_mod._match_system_control_goal("Turn on Wi-Fi") == ("set_wifi", {"state": "on"})
    assert sys_mod._match_system_control_goal("enable wi-fi") == ("set_wifi", {"state": "on"})
    assert sys_mod._match_system_control_goal("What Wi-Fi network am I on?") is None


def test_set_wifi_runs_networksetup_with_detected_device(monkeypatch):
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if "-listallhardwareports" in cmd:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="Hardware Port: Wi-Fi\nDevice: en0\nEthernet Address: aa:bb\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(sys_mod.subprocess, "run", fake_run)
    out = sys_mod._set_wifi({"state": "off"})
    assert "Turned Wi-Fi off (en0)." == out
    assert calls[-1] == ["/usr/sbin/networksetup", "-setairportpower", "en0", "off"]


def test_set_wifi_rejects_invalid_state():
    with pytest.raises(ValueError):
        sys_mod._set_wifi({"state": "maybe"})
