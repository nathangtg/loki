from __future__ import annotations

import http.client
import json
import subprocess
import threading
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.server import handler, local_auth

TEST_TOKEN = "1234567890abcdef" * 4  # Synthetic credential, never used outside the test server.
AUTH = ("Authorization", f"Bearer {TEST_TOKEN}")


@pytest.fixture
def api(monkeypatch):
    calls = []
    monkeypatch.setattr(handler, "_start_job", lambda command, *_: calls.append(command) or "fixture")
    monkeypatch.setattr(handler, "stop_system_speech", lambda: calls.append("stop speech"))
    monkeypatch.setattr(handler, "get_poster", lambda: SimpleNamespace(release_all=lambda: calls.append("release")))

    with handler.LokiHTTPServer(0, TEST_TOKEN) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()

        def request(method, path, *headers, body=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            with closing(connection):
                connection.putrequest(method, path, skip_host=True)
                if not any(name.lower() == "host" for name, _ in headers):
                    connection.putheader("Host", f"127.0.0.1:{server.server_port}")
                for name, value in headers:
                    connection.putheader(name, value)
                if body is not None:
                    connection.putheader("Content-Length", str(len(body)))
                connection.endheaders(body)
                response = connection.getresponse()
                assert not any(name.lower().startswith("access-control-") for name, _ in response.getheaders())
                return response.status, json.loads(response.read())

        try:
            yield request, calls
        finally:
            server.shutdown()
            worker.join(timeout=2)


def test_health_is_public_and_browser_preflight_is_denied(api):
    request, _ = api
    assert request("GET", "/health") == (200, {"status": "ok"})
    assert request("OPTIONS", "/assist", ("Origin", "https://example.test"))[0] == 405


def test_authorized_readiness_is_distinct_from_liveness(api, monkeypatch):
    request, _ = api
    monkeypatch.setattr(handler, "readiness", lambda: (503, {"status": "starting"}))
    assert request("GET", "/ready", AUTH) == (503, {"status": "starting"})
    assert request("GET", "/health") == (200, {"status": "ok"})


@pytest.mark.parametrize("method,path", [
    ("POST", "/assist"),
    ("POST", "/assist/audio"),
    ("POST", "/reply/fixture"),
    ("POST", "/tts/stop"),
    ("POST", "/cancel"),
    ("POST", "/screen/frame"),
    ("POST", "/voice/session"),
    ("POST", "/voice/session/fixture/audio"),
    ("POST", "/voice/session/fixture/reply"),
    ("POST", "/voice/session/fixture/cancel"),
    ("GET", "/result/fixture"),
    ("GET", "/ready"),
    ("GET", "/voice/session/fixture/events"),
    ("GET", "/voice/session/fixture/audio"),
])
def test_protected_routes_reject_before_dispatch(api, method, path):
    request, calls = api
    # A POST with bytes still outstanding would block if the endpoint tried to read the body.
    headers = [("Content-Length", "1")] if method == "POST" else []
    assert request(method, path, *headers)[0] == 401
    assert calls == []


def test_rejects_invalid_credentials_origins_and_hosts(api):
    request, calls = api
    assert request("POST", "/assist", ("Authorization", "Bearer FAKE-KEY-FOR-TESTING"))[0] == 401
    assert request("POST", "/assist", AUTH, AUTH)[0] == 401
    assert request("POST", "/assist", AUTH, ("Origin", "null"))[0] == 403
    assert request("POST", "/assist", AUTH, ("Host", "not-loopback.test"))[0] == 403
    assert request("GET", "/health", ("Host", "not-loopback.test"))[0] == 403
    assert calls == []


def test_authorized_command_and_cancel_reach_handlers(api, monkeypatch):
    request, calls = api
    cancel_event = threading.Event()
    monkeypatch.setattr(handler, "job_cancel_events", {"fixture": cancel_event})
    assert request("POST", "/assist", AUTH, body=b'{"command":"fixture"}')[0] == 202
    assert request("POST", "/cancel", AUTH) == (200, {"status": "ok", "cancelled": 1})
    assert cancel_event.is_set()
    assert calls == ["fixture", "stop speech", "release"]


def test_explicit_environment_credential_requires_valid_format(monkeypatch):
    def unexpected_lookup(*_args, **_kwargs):
        pytest.fail("An explicit credential must not fall back to Keychain")

    monkeypatch.setattr(local_auth, "_security", unexpected_lookup)
    assert local_auth.load_local_api_token(TEST_TOKEN) == TEST_TOKEN
    for invalid in ("", "not-hex", TEST_TOKEN + "\n"):
        with pytest.raises(local_auth.LocalAuthError):
            local_auth.load_local_api_token(invalid)


def test_keychain_creation_uses_prompt_not_argv_and_reads_back(monkeypatch):
    monkeypatch.setattr(local_auth.sys, "platform", "darwin")
    login = str(Path.home() / "Library/Keychains/login.keychain-db")
    replies = iter([
        (local_auth._ITEM_NOT_FOUND, ""),
        (0, f'    "{login}"\n'),
        (0, ""),
        (0, f"{TEST_TOKEN}\n"),
    ])
    commands = []

    def security(argv, **kwargs):
        commands.append((argv, kwargs))
        code, stdout = next(replies)
        return subprocess.CompletedProcess(argv, code, stdout, "")

    monkeypatch.setattr(local_auth.subprocess, "run", security)
    assert local_auth.load_local_api_token(None) == TEST_TOKEN
    argv, options = commands[2]
    assert argv[1] == "add-generic-password" and argv[-1] == "-w"
    assert "-U" not in argv and "-A" not in argv
    first, second = options["input"].splitlines()
    assert first == second and len(first) == 64 and first not in argv
    assert options["start_new_session"] is True
    assert commands[0][0] == commands[3][0]


def test_keychain_read_failure_does_not_generate_a_replacement(monkeypatch):
    monkeypatch.setattr(local_auth.sys, "platform", "darwin")

    def locked(command, *_args, **_kwargs):
        assert command == "find-generic-password"
        return subprocess.CompletedProcess([], 1, "", "private keychain detail")

    monkeypatch.setattr(local_auth, "_security", locked)
    with pytest.raises(local_auth.LocalAuthError, match="Unlock the login Keychain") as exc:
        local_auth.load_local_api_token(None)
    assert "private keychain detail" not in str(exc.value)
