from __future__ import annotations

import json
import threading
import time
from http.client import HTTPConnection

import pytest

from src.inference import llm, ollama
from src.server import models_api
from src.server.handler import LokiHTTPServer

TOKEN = "a" * 64


@pytest.fixture
def isolated_model_state(tmp_path, monkeypatch):
    cfg_path = tmp_path / "model_selection.json"
    monkeypatch.setenv("LOKI_MODEL_CONFIG_PATH", str(cfg_path))
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    monkeypatch.setattr(llm, "LLM_BACKEND", "llamacpp")
    monkeypatch.setattr(llm, "MODEL_PATH", "")
    monkeypatch.setattr(llm, "MMPROJ_PATH", "")
    monkeypatch.setattr(llm, "MLX_MODEL_PATH", "")
    monkeypatch.setattr(llm, "OLLAMA_MODEL", "")
    monkeypatch.setattr(llm, "OLLAMA_HOST", "http://127.0.0.1:11434")
    monkeypatch.setattr(llm, "_llm_instance", None)
    monkeypatch.setattr(llm, "_mm_llm_instance", None)
    monkeypatch.setattr(llm, "_mlx_instance", None)
    monkeypatch.setattr(llm, "_ollama_loaded_model", None)
    monkeypatch.setattr(ollama, "unload_model", lambda *a, **kw: True)
    return cfg_path


@pytest.fixture
def local_server(isolated_model_state):
    server = LokiHTTPServer(0, TOKEN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def _request(server: LokiHTTPServer, method: str, path: str, body: dict | None = None):
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers = {"Authorization": f"Bearer {TOKEN}"}
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=payload, headers=headers)
    resp = conn.getresponse()
    data = json.loads(resp.read().decode("utf-8"))
    conn.close()
    return resp.status, data


def test_get_models_and_select_ollama_persists(local_server, isolated_model_state, monkeypatch):
    monkeypatch.setattr(
        ollama,
        "probe_ollama",
        lambda host=None: {"running": True, "host": "http://127.0.0.1:11434", "version": "0.6.0", "error": None},
    )
    monkeypatch.setattr(
        ollama,
        "list_models",
        lambda host=None: [
            {
                "name": "gemma3:4b",
                "size_bytes": 3_000_000_000,
                "digest": "sha256:abc",
                "modified_at": "",
                "family": "gemma3",
                "parameter_size": "4B",
                "quantization_level": "Q4_K_M",
            }
        ],
    )

    status, inv = _request(local_server, "GET", "/models")
    assert status == 200
    assert inv["ollama"]["running"] is True
    assert inv["ollama"]["models"][0]["name"] == "gemma3:4b"

    status, selected = _request(
        local_server,
        "POST",
        "/models/select",
        {"backend": "ollama", "ollama_model": "gemma3:4b"},
    )
    assert status == 200
    assert selected["active"]["backend"] == "ollama"
    assert selected["active"]["ollama_model"] == "gemma3:4b"
    assert isolated_model_state.is_file()
    saved = json.loads(isolated_model_state.read_text(encoding="utf-8"))
    assert saved["backend"] == "ollama"
    assert saved["ollama_model"] == "gemma3:4b"

    # /ready exposes active_llm
    status, ready = _request(local_server, "GET", "/ready")
    assert ready["active_llm"] == {"backend": "ollama", "display_name": "gemma3:4b"}


def test_select_local_gguf_validates_file_and_switches(local_server, tmp_path):
    gguf = tmp_path / "demo.gguf"
    gguf.write_bytes(b"GGUF")
    mmproj = tmp_path / "mmproj-demo.gguf"
    mmproj.write_bytes(b"GGUF")

    status, err = _request(
        local_server,
        "POST",
        "/models/select",
        {"backend": "llamacpp", "model_path": str(tmp_path / "missing.gguf")},
    )
    assert status == 400
    assert "not found" in err["message"].lower()

    status, res = _request(
        local_server,
        "POST",
        "/models/select",
        {"backend": "llamacpp", "model_path": str(gguf), "mmproj_path": str(mmproj)},
    )
    assert status == 200
    assert res["active"]["backend"] == "llamacpp"
    assert res["active"]["display_name"] == "demo.gguf"


def test_ollama_pull_lifecycle_and_strict_offline_block(local_server, monkeypatch):
    monkeypatch.setattr(
        ollama,
        "probe_ollama",
        lambda host=None: {"running": True, "host": "http://127.0.0.1:11434", "version": "0.6.0", "error": None},
    )
    installed = []
    monkeypatch.setattr(ollama, "list_models", lambda host=None: list(installed))

    def fake_pull(tag, *, host=None, on_progress=None, cancel_event=None):
        if on_progress:
            on_progress({"status": "pulling layer", "digest": "sha256:1", "completed": 50, "total": 100})
        installed.append(
            {
                "name": tag,
                "size_bytes": 100,
                "digest": "sha256:1",
                "modified_at": "",
                "family": "gemma",
                "parameter_size": "2B",
                "quantization_level": "Q4_K_M",
            }
        )
        return {"status": "success", "digest": "sha256:1", "completed": 100, "total": 100}

    monkeypatch.setattr(ollama, "pull_model", fake_pull)

    status, job = _request(
        local_server,
        "POST",
        "/models/ollama/pull",
        {"tag": "gemma3:4b", "auto_select": True},
    )
    assert status == 202
    pull_id = job["pull_id"]

    deadline = time.monotonic() + 3.0
    final = job
    while time.monotonic() < deadline:
        status, final = _request(local_server, "GET", f"/models/ollama/pull/{pull_id}")
        assert status == 200
        if final["done"]:
            break
        time.sleep(0.05)

    assert final["done"] is True
    assert final["status"] == "completed"
    assert final["selected"] is True
    assert llm.LLM_BACKEND == "ollama"
    assert llm.OLLAMA_MODEL == "gemma3:4b"

    # Strict offline blocks pulls with 403
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", True)
    status, blocked = _request(local_server, "POST", "/models/ollama/pull", {"tag": "llama3.2:3b"})
    assert status == 403
    assert "offline" in blocked["message"].lower()

    # Cleanup pull store for isolation
    with models_api._pulls_lock:
        models_api._pulls.clear()
        models_api._pull_cancel_events.clear()
