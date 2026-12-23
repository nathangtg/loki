from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from src.tools.utils import mac_bridge


def _make_fake_bridge(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake_bridge.py"
    script.write_text(f"#!{sys.executable}\n{body}\n", encoding="utf-8")
    script.chmod(0o755)
    return script


def test_mac_bridge_round_trip(tmp_path: Path) -> None:
    script = _make_fake_bridge(
        tmp_path,
        """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    print(json.dumps({"id": req["id"], "ok": True, "result": {"echo": req["op"], "params": req["params"]}}), flush=True)
""",
    )
    client = mac_bridge.MacBridgeClient(binary_path=script)
    try:
        res = client.call("health", {"a": 1})
        assert res == {"echo": "health", "params": {"a": 1}}
        res2 = client.call("ax.find_app_pid", {"app_name": "Finder"})
        assert res2 == {"echo": "ax.find_app_pid", "params": {"app_name": "Finder"}}
    finally:
        client.close()


def test_mac_bridge_surfaces_error(tmp_path: Path) -> None:
    script = _make_fake_bridge(
        tmp_path,
        """
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    print(json.dumps({"id": req["id"], "ok": False, "error": {"code": "ax_not_trusted", "message": "Denied"}}), flush=True)
""",
    )
    client = mac_bridge.MacBridgeClient(binary_path=script)
    try:
        with pytest.raises(mac_bridge.MacBridgeError) as exc_info:
            client.call("ax.snapshot")
        assert exc_info.value.code == "ax_not_trusted"
    finally:
        client.close()


def test_mac_bridge_restarts_after_exit(tmp_path: Path) -> None:
    counter = tmp_path / "calls.txt"
    script = _make_fake_bridge(
        tmp_path,
        f"""
import json, sys, pathlib
p = pathlib.Path({json.dumps(str(counter))})
line = sys.stdin.readline()
req = json.loads(line)
count = int(p.read_text()) if p.exists() else 0
count += 1
p.write_text(str(count))
if count == 1:
    sys.exit(0)
print(json.dumps({{"id": req["id"], "ok": True, "result": {{"attempt": count}}}}), flush=True)
""",
    )
    client = mac_bridge.MacBridgeClient(binary_path=script)
    try:
        assert client.call("health") == {"attempt": 2}
    finally:
        client.close()


def test_mac_bridge_disabled_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOKI_MAC_BRIDGE", "0")
    assert mac_bridge.is_enabled() is False
    ok, res = mac_bridge.try_call("health")
    assert (ok, res) == (False, None)
