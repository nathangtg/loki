from __future__ import annotations

import atexit
import json
import logging
import os
import platform
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Optional

from src.runtime_policy import OfflinePolicyError, strict_offline

LOGGER = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_MODEL_NAME = "Apple Foundation Model (On-Device)"


class AppleFMError(RuntimeError):
    """Raised when Apple Foundation Models is unavailable or returns a generation error."""


def find_helper_binary() -> Optional[Path]:
    """Locates the compiled LokiAppleFM Swift bridge executable."""
    override = os.getenv("LOKI_APPLE_FM_BIN", "").strip()
    if override:
        p = Path(override).expanduser()
        return p if p.is_file() and os.access(p, os.X_OK) else None

    pkg_build = _REPO_ROOT / "interface" / "loki-macos" / ".build"
    candidates = [
        pkg_build / "release" / "LokiAppleFM",
        pkg_build / "arm64-apple-macosx" / "release" / "LokiAppleFM",
        pkg_build / "debug" / "LokiAppleFM",
        pkg_build / "arm64-apple-macosx" / "debug" / "LokiAppleFM",
        pkg_build / "out" / "Products" / "Release" / "LokiAppleFM",
        pkg_build / "out" / "Products" / "Debug" / "LokiAppleFM",
        pkg_build / "Loki.app" / "Contents" / "Helpers" / "LokiAppleFM",
        Path("/Applications/Loki.app/Contents/Helpers/LokiAppleFM"),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def probe_apple_fm(*, timeout: float = 3.0) -> dict[str, Any]:
    """Checks whether Apple Foundation Models is available on this Mac."""
    if sys.platform != "darwin":
        return {
            "available": False,
            "reason": "Apple Foundation Models requires macOS 26 or later on Apple Silicon.",
            "model": _DEFAULT_MODEL_NAME,
            "macos_version": "",
            "helper_path": None,
        }

    mac_ver = platform.mac_ver()[0] or ""
    helper = find_helper_binary()
    if helper is None:
        return {
            "available": False,
            "reason": "Build the macOS helper (`make build`) to enable Apple Foundation Models.",
            "model": _DEFAULT_MODEL_NAME,
            "macos_version": mac_ver,
            "helper_path": None,
        }

    try:
        proc = subprocess.run(
            [str(helper), "--check"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            detail = (proc.stderr or "").strip() or f"LokiAppleFM exited with status {proc.returncode}"
            return {
                "available": False,
                "reason": detail,
                "model": _DEFAULT_MODEL_NAME,
                "macos_version": mac_ver,
                "helper_path": str(helper),
            }
        data = json.loads(proc.stdout.strip().splitlines()[-1])
        return {
            "available": bool(data.get("available")),
            "reason": data.get("reason"),
            "model": str(data.get("model") or _DEFAULT_MODEL_NAME),
            "macos_version": str(data.get("macos_version") or mac_ver),
            "helper_path": str(helper),
        }
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "reason": f"Could not query Apple Foundation Models: {exc}",
            "model": _DEFAULT_MODEL_NAME,
            "macos_version": mac_ver,
            "helper_path": str(helper),
        }


def _flatten_messages(messages: list[dict[str, Any]]) -> tuple[str, str]:
    system_parts: list[str] = []
    dialogue_parts: list[str] = []
    for msg in messages:
        role = str(msg.get("role") or "user").strip().lower()
        content = msg.get("content", "")
        if isinstance(content, list):
            content = "\n".join(
                str(p.get("text", ""))
                for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            )
        text = str(content).strip()
        if not text:
            continue
        if role == "system":
            system_parts.append(text)
        elif role == "assistant":
            dialogue_parts.append(f"Assistant: {text}")
        else:
            dialogue_parts.append(text if len(messages) <= 2 else f"User: {text}")
    return "\n\n".join(system_parts), "\n\n".join(dialogue_parts)


class _AppleFMWorker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._req_id = 0

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        helper = find_helper_binary()
        if helper is None:
            raise AppleFMError("LokiAppleFM helper binary not found. Run `make build` first.")
        self._proc = subprocess.Popen(
            [str(helper), "--serve"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        return self._proc

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        num_predict: int = 2048,
        temperature: float = 0.0,
        json_format: bool = False,
    ) -> tuple[str, Optional[dict[str, int]]]:
        if strict_offline():
            raise OfflinePolicyError("Set LOKI_LLM_BACKEND=llamacpp for strict offline mode.")
        system, prompt = _flatten_messages(messages)
        if not prompt:
            raise AppleFMError("Empty prompt.")

        with self._lock:
            self._req_id += 1
            req_id = self._req_id
            payload = (
                json.dumps(
                    {
                        "id": req_id,
                        "system": system,
                        "prompt": prompt,
                        "temperature": temperature,
                        "max_tokens": num_predict,
                        "json_format": json_format,
                    }
                )
                + "\n"
            )
            proc = self._ensure_started()
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
                raw_line = proc.stdout.readline()
            except BrokenPipeError:
                self._stop_locked()
                proc = self._ensure_started()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(payload)
                proc.stdin.flush()
                raw_line = proc.stdout.readline()

            if not raw_line:
                stderr_tail = ""
                if proc.stderr is not None and proc.poll() is not None:
                    stderr_tail = (proc.stderr.read() or "").strip()
                self._stop_locked()
                raise AppleFMError(stderr_tail or "LokiAppleFM helper terminated unexpectedly.")

        try:
            resp = json.loads(raw_line)
        except ValueError as exc:
            raise AppleFMError("LokiAppleFM returned malformed JSON.") from exc

        if not resp.get("ok"):
            raise AppleFMError(str(resp.get("error") or "Apple Foundation Model generation failed."))

        content = str(resp.get("content") or "").strip()
        usage_raw = resp.get("usage")
        usage = usage_raw if isinstance(usage_raw, dict) else None
        return content, usage

    def unload(self) -> bool:
        with self._lock:
            return self._stop_locked()

    def _stop_locked(self) -> bool:
        if self._proc is None:
            return False
        was_alive = self._proc.poll() is None
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
        except OSError:
            pass
        if was_alive:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=2.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    self._proc.kill()
                except OSError:
                    pass
        self._proc = None
        return was_alive


_worker = _AppleFMWorker()
atexit.register(_worker.unload)


def is_loaded() -> bool:
    return _worker.is_running()


def unload() -> bool:
    return _worker.unload()


def chat(
    messages: list[dict[str, Any]],
    *,
    num_predict: int = 2048,
    temperature: float = 0.0,
    json_format: bool = False,
) -> tuple[str, Optional[dict[str, int]]]:
    return _worker.chat(
        messages,
        num_predict=num_predict,
        temperature=temperature,
        json_format=json_format,
    )
