import json
import os
import secrets
import select
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from contextlib import ExitStack
from pathlib import Path

import pytest


def test_managed_backend_owns_an_ephemeral_authenticated_port_and_exits_on_parent_eof(tmp_path):
    server = Path(__file__).resolve().parents[2] / "server.py"
    token = secrets.token_hex(32)
    env = {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "LOKI_API_TOKEN": token,
        "LOKI_OFFLINE_STRICT": "1",
        "LOKI_LLM_BACKEND": "llamacpp",
    }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with socket.socket() as occupied, ExitStack() as stack:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        other_port = occupied.getsockname()[1]
        child = stack.enter_context(subprocess.Popen(
            [sys.executable, "-B", str(server), "--managed", "--port", str(other_port)],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ))
        try:
            assert select.select([child.stdout], [], [], 20)[0], "No startup handshake"
            port = int(child.stdout.readline())
            assert 0 < port < 65536 and port != other_port
            url = f"http://127.0.0.1:{port}"
            for headers in ({}, {"Authorization": f"Bearer {secrets.token_hex(32)}"}):
                with pytest.raises(urllib.error.HTTPError) as exc:
                    opener.open(urllib.request.Request(f"{url}/ready", headers=headers), timeout=5)
                assert exc.value.code == 401
            with opener.open(f"{url}/health", timeout=5) as response:
                assert json.load(response) == {"status": "ok"}
            auth = {"Authorization": f"Bearer {token}"}
            with pytest.raises(urllib.error.HTTPError) as exc:
                opener.open(urllib.request.Request(f"{url}/ready", headers=auth), timeout=5)
            assert exc.value.code == 503
            assert json.load(exc.value)["profile"] == "strict_offline"
            with pytest.raises(urllib.error.HTTPError) as exc:
                opener.open(urllib.request.Request(f"{url}/voice/setup", headers=auth, method="POST"), timeout=5)
            assert exc.value.code == 403
            assert (tmp_path / "Library" / "Application Support" / "LOKI" / "data").is_dir()
            child.stdin.close()
            assert child.wait(timeout=8) == 0
        finally:
            if child.poll() is None:
                child.kill()
