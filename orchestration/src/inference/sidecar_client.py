from __future__ import annotations

import http.client
import json
import os
import socket
from typing import Any, Optional

from src.inference import config

# A first call can include loading the model (up to the runtime's 120 s startup limit) plus generation.
_DEFAULT_TIMEOUT_S = 330.0


class SidecarError(RuntimeError):
    def __init__(self, message: str, *, status: Optional[int] = None, code: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class SidecarUnavailable(SidecarError):
    """The loki-runtime inference socket is missing or not answering."""


class SidecarBusy(SidecarError):
    """The worker is serving a request and cannot be evicted or reconfigured."""


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._unix_path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self._unix_path)
        except OSError:
            sock.close()
            raise
        self.sock = sock


def _request(method: str, path: str, payload: Optional[dict] = None, *, timeout: float = _DEFAULT_TIMEOUT_S) -> dict:
    sock_path = os.path.expanduser(config.INFER_SOCK)
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    conn = _UnixHTTPConnection(sock_path, timeout)
    try:
        conn.request(method, path, body=body, headers={"Content-Type": "application/json"} if body else {})
        response = conn.getresponse()
        raw = response.read()
        status = response.status
    except (OSError, http.client.HTTPException) as exc:
        raise SidecarUnavailable(
            "loki-runtime inference socket is unavailable. Start `loki-runtime serve` or set LOKI_INFER_MODE=inprocess."
        ) from exc
    finally:
        conn.close()

    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        raise SidecarError("Inference sidecar returned invalid JSON", status=status) from None
    if not isinstance(data, dict):
        raise SidecarError("Inference sidecar returned an unexpected payload", status=status)
    if status == 409:
        raise SidecarBusy(str(data.get("message") or "Inference worker is busy"), status=status, code="busy")
    if status >= 400:
        message = data.get("message")
        if not message and isinstance(data.get("error"), dict):
            message = data["error"].get("message")
        raise SidecarError(
            str(message or f"Inference sidecar error (HTTP {status})"), status=status, code=str(data.get("code", ""))
        )
    return data


def worker_spec(
    model_path: str,
    *,
    n_ctx: int,
    n_gpu_layers: int,
    n_batch: int,
    kv_type: Optional[int] = None,
    mlock: bool = False,
) -> dict[str, Any]:
    """Describes the worker the runtime must run. The path is verified by the caller before it is sent."""
    spec: dict[str, Any] = {
        "model_path": os.path.abspath(os.path.expanduser(model_path)),
        "n_ctx": n_ctx,
        "n_gpu_layers": n_gpu_layers,
        "n_batch": n_batch,
        "mlock": mlock,
    }
    if kv_type is not None:
        spec["kv_type"] = kv_type
    return spec


def chat_completion(
    messages: list[dict],
    *,
    spec: dict[str, Any],
    max_tokens: int,
    temperature: float,
    grammar: Optional[str] = None,
) -> dict:
    payload: dict[str, Any] = {
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "cache_prompt": True,
        "loki_worker": spec,
    }
    if grammar:
        payload["grammar"] = grammar
    return _request("POST", "/v1/chat/completions", payload)


def embed(texts: list[str], *, spec: dict[str, Any]) -> list[list[float]]:
    data = _request("POST", "/v1/embeddings", {"input": texts, "loki_worker": spec})
    items = sorted(data.get("data") or [], key=lambda item: item.get("index", 0))
    if len(items) != len(texts):
        raise SidecarError("Inference sidecar returned the wrong number of embeddings")
    return [item["embedding"] for item in items]


def evict(targets: list[str]) -> dict[str, str]:
    """Stops idle workers; raises SidecarBusy if any is serving a request."""
    return _request("POST", "/v1/evict", {"targets": targets}, timeout=30.0).get("results", {})


def status() -> dict:
    return _request("GET", "/v1/status", timeout=5.0)
