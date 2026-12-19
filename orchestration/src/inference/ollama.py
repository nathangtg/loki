from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
from collections.abc import Callable
from typing import Any, Optional

import requests

from src.runtime_policy import reject_network_in_offline

LOGGER = logging.getLogger(__name__)

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_NO_PROXY = {"http": None, "https": None}


class OllamaError(RuntimeError):
    """Raised when the local Ollama daemon cannot be reached or returns an error."""


class OllamaPullCancelled(OllamaError):
    """Raised when a model pull is cancelled by the user."""


def normalize_ollama_host(raw: Optional[str] = None) -> str:
    """Normalizes and validates a local loopback Ollama URL."""
    value = (raw or DEFAULT_OLLAMA_HOST).strip()
    if not value:
        value = DEFAULT_OLLAMA_HOST
    if "://" not in value:
        value = f"http://{value}"
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != "http" or parsed.username or parsed.password:
        raise OllamaError("Ollama host must be an unauthenticated local http://127.0.0.1 address.")
    hostname = (parsed.hostname or "").lower()
    if hostname not in _LOOPBACK_HOSTS:
        raise OllamaError("Only local Ollama hosts (127.0.0.1 or localhost) are allowed.")
    try:
        port = parsed.port or 11434
    except ValueError:
        raise OllamaError("Invalid Ollama port.") from None
    if not (1 <= port <= 65535):
        raise OllamaError("Invalid Ollama port.")
    host_str = "127.0.0.1" if hostname == "localhost" else (f"[{hostname}]" if ":" in hostname else hostname)
    return f"http://{host_str}:{port}"


def valid_ollama_tag(tag: str) -> bool:
    """Checks that an Ollama model tag is well-formed and free of path traversal or whitespace."""
    if not isinstance(tag, str):
        return False
    stripped = tag.strip()
    if not stripped or ".." in stripped or "//" in stripped:
        return False
    return bool(_TAG_PATTERN.fullmatch(stripped))


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    return session


def probe_ollama(host: Optional[str] = None, *, timeout: float = 1.5) -> dict[str, Any]:
    """Checks whether the local Ollama daemon is listening on loopback."""
    try:
        base = normalize_ollama_host(host)
    except OllamaError as exc:
        return {"running": False, "host": host or DEFAULT_OLLAMA_HOST, "version": None, "error": str(exc)}

    try:
        with _session() as sess:
            resp = sess.get(f"{base}/api/version", timeout=timeout, proxies=_NO_PROXY)
            if resp.status_code == 200:
                version = resp.json().get("version")
                return {"running": True, "host": base, "version": str(version) if version else None, "error": None}
            # Older Ollama versions may not expose /api/version; fall back to /api/tags.
            tags_resp = sess.get(f"{base}/api/tags", timeout=timeout, proxies=_NO_PROXY)
            if tags_resp.status_code == 200:
                return {"running": True, "host": base, "version": None, "error": None}
            return {
                "running": False,
                "host": base,
                "version": None,
                "error": f"Ollama returned HTTP {tags_resp.status_code}",
            }
    except requests.RequestException:
        return {
            "running": False,
            "host": base,
            "version": None,
            "error": "Ollama is not running on this Mac.",
        }


def list_models(host: Optional[str] = None, *, timeout: float = 3.0) -> list[dict[str, Any]]:
    """Lists models already downloaded in the local Ollama daemon (loopback only)."""
    base = normalize_ollama_host(host)
    try:
        with _session() as sess:
            resp = sess.get(f"{base}/api/tags", timeout=timeout, proxies=_NO_PROXY)
            resp.raise_for_status()
            payload = resp.json()
    except requests.RequestException as exc:
        raise OllamaError(f"Could not reach local Ollama at {base}: {exc}") from exc
    except ValueError as exc:
        raise OllamaError("Ollama returned invalid JSON from /api/tags.") from exc

    raw_models = payload.get("models")
    if not isinstance(raw_models, list):
        return []

    models: list[dict[str, Any]] = []
    for item in raw_models:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        details = item.get("details") if isinstance(item.get("details"), dict) else {}
        models.append(
            {
                "name": str(item["name"]),
                "size_bytes": int(item.get("size") or 0),
                "digest": str(item.get("digest") or ""),
                "modified_at": str(item.get("modified_at") or ""),
                "family": str(details.get("family") or ""),
                "parameter_size": str(details.get("parameter_size") or ""),
                "quantization_level": str(details.get("quantization_level") or ""),
            }
        )
    models.sort(key=lambda m: m["name"].lower())
    return models


def _strip_data_uri(encoded: str) -> str:
    if encoded.startswith("data:") and "," in encoded:
        return encoded.split(",", 1)[1]
    return encoded


def chat(
    model: str,
    messages: list[dict[str, Any]],
    *,
    host: Optional[str] = None,
    num_predict: int = 2048,
    temperature: float = 0.0,
    num_ctx: int = 4096,
    json_format: bool = False,
    images: Optional[list[str]] = None,
    keep_alive: str | int = "5m",
    timeout: float = 180.0,
) -> tuple[str, Optional[dict[str, int]]]:
    """Runs a chat completion against the local Ollama daemon."""
    if not valid_ollama_tag(model):
        raise OllamaError(f"Invalid Ollama model name: {model!r}")
    base = normalize_ollama_host(host)

    ollama_messages: list[dict[str, Any]] = []
    for msg in messages:
        role = str(msg.get("role", "user"))
        content = msg.get("content", "")
        if isinstance(content, list):
            text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            content = "\n".join(part for part in text_parts if part)
        entry: dict[str, Any] = {"role": role, "content": str(content)}
        ollama_messages.append(entry)

    if images and ollama_messages:
        clean_images = [_strip_data_uri(img) for img in images if isinstance(img, str) and img]
        if clean_images:
            for entry in reversed(ollama_messages):
                if entry["role"] == "user":
                    entry["images"] = clean_images
                    break

    body: dict[str, Any] = {
        "model": model.strip(),
        "messages": ollama_messages,
        "stream": False,
        "keep_alive": keep_alive,
        "options": {
            "temperature": temperature,
            "num_predict": num_predict,
            "num_ctx": num_ctx,
        },
    }
    if json_format:
        body["format"] = "json"

    try:
        with _session() as sess:
            resp = sess.post(f"{base}/api/chat", json=body, timeout=timeout, proxies=_NO_PROXY)
    except requests.RequestException as exc:
        raise OllamaError(f"Ollama request failed ({base}): {exc}") from exc

    if resp.status_code != 200:
        detail = ""
        try:
            detail = str(resp.json().get("error") or "")
        except ValueError:
            detail = resp.text[:200]
        raise OllamaError(detail or f"Ollama returned HTTP {resp.status_code}")

    try:
        data = resp.json()
    except ValueError as exc:
        raise OllamaError("Ollama returned invalid JSON from /api/chat.") from exc

    if data.get("error"):
        raise OllamaError(str(data["error"]))

    message = data.get("message") if isinstance(data.get("message"), dict) else {}
    content = str(message.get("content") or "").strip()
    usage: Optional[dict[str, int]] = None
    prompt_tokens = data.get("prompt_eval_count")
    completion_tokens = data.get("eval_count")
    if isinstance(prompt_tokens, int) or isinstance(completion_tokens, int):
        usage = {
            "prompt_tokens": int(prompt_tokens or 0),
            "completion_tokens": int(completion_tokens or 0),
        }
    return content, usage


def unload_model(model: str, *, host: Optional[str] = None, timeout: float = 5.0) -> bool:
    """Asks the local Ollama daemon to evict a resident model from memory."""
    if not model or not valid_ollama_tag(model):
        return False
    try:
        base = normalize_ollama_host(host)
    except OllamaError:
        return False
    try:
        with _session() as sess:
            resp = sess.post(
                f"{base}/api/chat",
                json={"model": model.strip(), "messages": [], "stream": False, "keep_alive": 0},
                timeout=timeout,
                proxies=_NO_PROXY,
            )
            return resp.status_code == 200
    except requests.RequestException:
        return False


def pull_model(
    tag: str,
    *,
    host: Optional[str] = None,
    on_progress: Optional[Callable[[dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: tuple[float, float] = (5.0, 600.0),
) -> dict[str, Any]:
    """Pulls a model through the local Ollama daemon with streaming progress.

    Always blocked in strict offline mode.
    """
    reject_network_in_offline()
    cleaned = tag.strip()
    if not valid_ollama_tag(cleaned):
        raise OllamaError(f"Invalid Ollama model tag: {tag!r}")
    base = normalize_ollama_host(host)

    last_update: dict[str, Any] = {"status": "starting", "digest": "", "completed": 0, "total": 0}
    try:
        with _session() as sess:
            with sess.post(
                f"{base}/api/pull",
                json={"name": cleaned, "stream": True},
                stream=True,
                timeout=timeout,
                proxies=_NO_PROXY,
            ) as resp:
                if resp.status_code != 200:
                    detail = ""
                    try:
                        detail = str(resp.json().get("error") or "")
                    except ValueError:
                        detail = resp.text[:200]
                    raise OllamaError(detail or f"Ollama pull failed with HTTP {resp.status_code}")

                for raw_line in resp.iter_lines(decode_unicode=True):
                    if cancel_event is not None and cancel_event.is_set():
                        raise OllamaPullCancelled("Pull cancelled by user.")
                    if not raw_line:
                        continue
                    try:
                        event = json.loads(raw_line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    if event.get("error"):
                        raise OllamaError(str(event["error"]))
                    last_update = {
                        "status": str(event.get("status") or ""),
                        "digest": str(event.get("digest") or ""),
                        "completed": int(event.get("completed") or 0),
                        "total": int(event.get("total") or 0),
                    }
                    if on_progress is not None:
                        on_progress(last_update)
    except OllamaPullCancelled:
        raise
    except requests.RequestException as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise OllamaPullCancelled("Pull cancelled by user.") from exc
        raise OllamaError(f"Could not pull {cleaned!r} from local Ollama: {exc}") from exc

    return last_update
