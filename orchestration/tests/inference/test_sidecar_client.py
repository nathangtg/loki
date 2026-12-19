from __future__ import annotations

import json
import shutil
import socketserver
import tempfile
import threading
from http.server import BaseHTTPRequestHandler

import numpy as np
import pytest

from src.inference import config, embeddings, grammar, llm, sidecar_client, telemetry

DIM = 768


class FakeRouter:
    """Stands in for loki-runtime's inference socket and records what the client sent."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict]] = []
        self.responses: dict[tuple[str, str], tuple[int, dict]] = {}
        self.dir = tempfile.mkdtemp(prefix="loki-sc-", dir="/tmp")
        self.path = f"{self.dir}/infer.sock"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def address_string(self):
                return "uds"

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else {}
                outer.requests.append((self.command, self.path, body))
                code, payload = outer.responses.get((self.command, self.path), (200, {}))
                raw = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _handle

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

            def get_request(self):
                request, _ = super().get_request()
                return request, ("uds", 0)

        self.server = Server(self.path, Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(self.dir, ignore_errors=True)


@pytest.fixture
def router(monkeypatch):
    fake = FakeRouter()
    monkeypatch.setattr(config, "INFER_SOCK", fake.path)
    yield fake
    fake.close()


SPEC = {"model_path": "/models/m.gguf", "n_ctx": 4096, "n_gpu_layers": -1, "n_batch": 512}


def chat_response(text="hello", **extra):
    return {
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        "telemetry": {"prompt_eval_ms": 12.5, "eval_ms": 30.0, "tokens_cached": 7, "tokens_evaluated": 3},
        **extra,
    }


def test_chat_completion_sends_spec_grammar_and_prompt_cache_flag(router):
    router.responses[("POST", "/v1/chat/completions")] = (200, chat_response())
    out = sidecar_client.chat_completion(
        [{"role": "user", "content": "hi"}], spec=SPEC, max_tokens=64, temperature=0.0, grammar='root ::= "x"'
    )
    assert out["choices"][0]["message"]["content"] == "hello"
    ((_, path, body),) = router.requests
    assert path == "/v1/chat/completions"
    assert body["grammar"] == 'root ::= "x"' and body["cache_prompt"] is True
    assert body["loki_worker"] == SPEC and body["max_tokens"] == 64


def test_grammar_is_omitted_when_not_requested(router):
    router.responses[("POST", "/v1/chat/completions")] = (200, chat_response())
    sidecar_client.chat_completion([], spec=SPEC, max_tokens=1, temperature=0.0)
    assert "grammar" not in router.requests[0][2]


def test_busy_and_error_statuses_map_to_typed_exceptions(router):
    router.responses[("POST", "/v1/evict")] = (409, {"status": "busy", "message": "serving"})
    with pytest.raises(sidecar_client.SidecarBusy):
        sidecar_client.evict(["llm"])

    router.responses[("POST", "/v1/chat/completions")] = (503, {"code": "llama_server_missing", "message": "no binary"})
    with pytest.raises(sidecar_client.SidecarError, match="no binary") as exc:
        sidecar_client.chat_completion([], spec=SPEC, max_tokens=1, temperature=0.0)
    assert exc.value.status == 503 and exc.value.code == "llama_server_missing"

    router.responses[("POST", "/v1/chat/completions")] = (400, {"error": {"message": "bad grammar"}})
    with pytest.raises(sidecar_client.SidecarError, match="bad grammar"):
        sidecar_client.chat_completion([], spec=SPEC, max_tokens=1, temperature=0.0)


def test_missing_socket_is_reported_as_unavailable(monkeypatch):
    monkeypatch.setattr(config, "INFER_SOCK", "/tmp/loki-definitely-missing.sock")
    with pytest.raises(sidecar_client.SidecarUnavailable, match="loki-runtime"):
        sidecar_client.status()


def test_embed_orders_vectors_by_index_and_checks_the_count(router):
    router.responses[("POST", "/v1/embeddings")] = (
        200,
        {"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]},
    )
    assert sidecar_client.embed(["a", "b"], spec=SPEC) == [[1.0], [2.0]]
    with pytest.raises(sidecar_client.SidecarError):
        sidecar_client.embed(["a", "b", "c"], spec=SPEC)


def test_worker_spec_makes_the_path_absolute():
    spec = sidecar_client.worker_spec("models/m.gguf", n_ctx=1024, n_gpu_layers=-1, n_batch=256, kv_type=8)
    assert spec["model_path"].startswith("/") and spec["model_path"].endswith("models/m.gguf")
    assert spec["kv_type"] == 8


@pytest.fixture
def sidecar_llm(monkeypatch):
    monkeypatch.setattr(llm, "INFER_MODE", "sidecar")
    monkeypatch.setattr(llm, "LLM_BACKEND", "llamacpp")
    monkeypatch.setattr(llm, "MODEL_PATH", "/models/m.gguf")
    monkeypatch.setattr(llm, "LORA_ADAPTER_PATH", "")
    monkeypatch.setattr(llm, "_sidecar_llm_used", False)
    monkeypatch.setattr(llm, "_llm_instance", None)
    monkeypatch.setattr(llm, "release_mlx_cache", lambda: None)

    def no_inprocess_model():
        raise AssertionError("sidecar mode must not load llama-cpp-python in-process")

    monkeypatch.setattr(llm, "_get_llm", no_inprocess_model)


def test_call_llm_uses_the_sidecar_with_grammar_text_and_records_telemetry(sidecar_llm, monkeypatch):
    sent, recorded = {}, {}

    def fake_chat(messages, **kwargs):
        sent.update(messages=messages, **kwargs)
        return chat_response('  {"a":1}  ')

    monkeypatch.setattr(llm.sidecar_client, "chat_completion", fake_chat)
    monkeypatch.setattr(
        telemetry, "record_llm", lambda seconds, usage=None, perf=None: recorded.update(perf=perf, usage=usage)
    )

    out = llm.call_llm("sys", "usr", num_predict=32, grammar='root ::= "x"')
    assert out == '{"a":1}'
    assert sent["grammar"] == 'root ::= "x"' and sent["max_tokens"] == 32
    assert sent["spec"]["model_path"] == "/models/m.gguf" and sent["spec"]["n_batch"] == llm.N_BATCH
    assert recorded["perf"] == {
        "prefill_ms": 12.5,
        "decode_ms": 30.0,
        "evaluated_prompt_tokens": 3,
        "reused_tokens": 7,
    }
    assert llm.is_llm_loaded()


def test_json_format_uses_the_generic_grammar_text_in_sidecar_mode(sidecar_llm, monkeypatch):
    monkeypatch.setattr(grammar, "INFER_MODE", "sidecar")
    sent = {}
    monkeypatch.setattr(llm.sidecar_client, "chat_completion", lambda m, **kw: sent.update(kw) or chat_response("{}"))
    llm.call_llm("s", "u", json_format=True)
    assert sent["grammar"] == grammar.GENERIC_JSON_OBJECT_GRAMMAR


def test_sidecar_mode_rejects_lora_adapters(sidecar_llm, monkeypatch):
    monkeypatch.setattr(llm, "LORA_ADAPTER_PATH", "/models/adapter.gguf")
    with pytest.raises(RuntimeError, match="LoRA"):
        llm.call_llm("s", "u")


def test_unload_llm_evicts_the_worker_and_surfaces_busy(sidecar_llm, monkeypatch):
    evicted = []
    monkeypatch.setattr(llm.sidecar_client, "evict", lambda targets: evicted.append(targets) or {})
    llm._sidecar_llm_used = True
    assert llm.unload_llm() is True
    assert evicted == [["llm"]] and not llm.is_llm_loaded()

    def busy(_targets):
        raise sidecar_client.SidecarBusy("busy", status=409)

    monkeypatch.setattr(llm.sidecar_client, "evict", busy)
    llm._sidecar_llm_used = True
    with pytest.raises(llm.LLMBusyError):
        llm.unload_llm()
    assert llm.is_llm_loaded()


def test_unload_llm_tolerates_a_missing_runtime(sidecar_llm, monkeypatch):
    def down(_targets):
        raise sidecar_client.SidecarUnavailable("down")

    monkeypatch.setattr(llm.sidecar_client, "evict", down)
    llm._sidecar_llm_used = True
    assert llm.unload_llm() is True


def test_sidecar_embeddings_apply_prompts_mrl_and_evict_on_unload(monkeypatch):
    calls = []

    def fake_embed(texts, *, spec):
        calls.append((texts, spec))
        return [[3.0, 4.0] + [0.0] * (DIM - 2) for _ in texts]

    evicted = []
    monkeypatch.setattr(embeddings, "INFER_MODE", "sidecar")
    monkeypatch.setattr(embeddings, "_embedding_model", None)
    monkeypatch.setattr(embeddings, "_gguf_model_path", lambda: "/models/embed.gguf")
    monkeypatch.setattr(embeddings.sidecar_client, "embed", fake_embed)
    monkeypatch.setattr(embeddings.sidecar_client, "evict", lambda targets: evicted.append(targets) or {})

    vec = embeddings.embed_query("find my notes", use_cache=False)
    assert len(vec) == embeddings._EMBED_DIM
    assert vec[:2] == pytest.approx([0.6, 0.8]) and np.linalg.norm(vec) == pytest.approx(1.0)
    texts, spec = calls[0]
    assert texts == [embeddings._QUERY_PROMPT + "find my notes"]
    assert spec["model_path"] == "/models/embed.gguf" and spec["n_ctx"] == 512

    long_text = "x" * 5000
    embeddings.embed_document(long_text, use_cache=False)
    assert len(calls[1][0][0]) == embeddings._SIDECAR_MAX_CHARS

    assert embeddings.unload_embedding_model() is True
    assert evicted == [["embeddings"]]
    assert embeddings.unload_embedding_model() is False
