from __future__ import annotations

import atexit
import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Optional

LOGGER = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parents[4]


class MacBridgeError(RuntimeError):
    """Raised when the native LokiMacBridge helper is unavailable or returns an error."""

    def __init__(self, message: str, *, code: str = "bridge_error") -> None:
        super().__init__(message)
        self.code = code


def is_enabled() -> bool:
    """Returns False when explicitly disabled (`LOKI_MAC_BRIDGE=0`) or off macOS."""
    if sys.platform != "darwin":
        return False
    return os.getenv("LOKI_MAC_BRIDGE", "1").strip().lower() not in ("0", "false", "no", "off")


def find_helper_binary() -> Optional[Path]:
    """Locates the compiled LokiMacBridge Swift helper executable."""
    override = os.getenv("LOKI_MAC_BRIDGE_BIN", "").strip()
    if override:
        p = Path(override).expanduser()
        return p if p.is_file() and os.access(p, os.X_OK) else None

    pkg_build = _REPO_ROOT / "interface" / "loki-macos" / ".build"
    candidates = [
        pkg_build / "release" / "LokiMacBridge",
        pkg_build / "arm64-apple-macosx" / "release" / "LokiMacBridge",
        pkg_build / "debug" / "LokiMacBridge",
        pkg_build / "arm64-apple-macosx" / "debug" / "LokiMacBridge",
        pkg_build / "out" / "Products" / "Release" / "LokiMacBridge",
        pkg_build / "out" / "Products" / "Debug" / "LokiMacBridge",
        pkg_build / "Loki.app" / "Contents" / "Helpers" / "LokiMacBridge",
        Path("/Applications/Loki.app/Contents/Helpers/LokiMacBridge"),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


class MacBridgeClient:
    """Thread-safe persistent JSONL stdio client for `LokiMacBridge`."""

    def __init__(self, binary_path: Optional[Path] = None) -> None:
        self._explicit_binary = binary_path
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._next_id = 1
        atexit.register(self.close)

    def _binary(self) -> Optional[Path]:
        return self._explicit_binary or find_helper_binary()

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        binary = self._binary()
        if binary is None:
            raise MacBridgeError("LokiMacBridge binary not found", code="not_found")
        try:
            self._proc = subprocess.Popen(
                [str(binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            raise MacBridgeError(f"Failed to start LokiMacBridge: {exc}", code="spawn_failed") from exc
        return self._proc

    def close(self) -> None:
        with self._lock:
            self._terminate_locked()

    def _terminate_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass

    def _readline_with_timeout(self, proc: subprocess.Popen[str], timeout: float) -> str:
        result: list[str] = []
        err: list[BaseException] = []

        def _read() -> None:
            try:
                assert proc.stdout is not None
                result.append(proc.stdout.readline())
            except BaseException as exc:  # pragma: no cover - defensive pipe read guard
                err.append(exc)

        thread = threading.Thread(target=_read, daemon=True)
        thread.start()
        thread.join(timeout=timeout)
        if thread.is_alive():
            self._terminate_locked()
            raise MacBridgeError(f"LokiMacBridge timed out after {timeout:.2f}s", code="timeout")
        if err:
            raise MacBridgeError(f"LokiMacBridge read failed: {err[0]}", code="io_error") from err[0]
        return result[0] if result else ""

    def call(
        self,
        op: str,
        params: Optional[dict[str, Any]] = None,
        *,
        timeout: float = 5.0,
        _allow_retry: bool = True,
    ) -> Any:
        if not is_enabled() and self._explicit_binary is None:
            raise MacBridgeError("LokiMacBridge disabled", code="disabled")

        with self._lock:
            proc = self._ensure_started()
            req_id = self._next_id
            self._next_id += 1
            payload = json.dumps({"id": req_id, "op": op, "params": params or {}}, separators=(",", ":"))
            try:
                assert proc.stdin is not None
                proc.stdin.write(payload + "\n")
                proc.stdin.flush()
            except OSError as exc:
                self._terminate_locked()
                if _allow_retry:
                    return self._call_unlocked_retry(op, params, timeout=timeout)
                raise MacBridgeError(f"LokiMacBridge write failed: {exc}", code="io_error") from exc

            raw = self._readline_with_timeout(proc, timeout=timeout)
            if not raw:
                self._terminate_locked()
                if _allow_retry:
                    return self._call_unlocked_retry(op, params, timeout=timeout)
                raise MacBridgeError("LokiMacBridge exited unexpectedly", code="eof")

            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                self._terminate_locked()
                raise MacBridgeError(f"Invalid JSON from LokiMacBridge: {exc}", code="bad_json") from exc

            if not data.get("ok"):
                error = data.get("error") or {}
                raise MacBridgeError(
                    str(error.get("message") or "LokiMacBridge error"),
                    code=str(error.get("code") or "bridge_error"),
                )
            return data.get("result")

    def _call_unlocked_retry(self, op: str, params: Optional[dict[str, Any]], *, timeout: float) -> Any:
        proc = self._ensure_started()
        req_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"id": req_id, "op": op, "params": params or {}}, separators=(",", ":"))
        assert proc.stdin is not None
        proc.stdin.write(payload + "\n")
        proc.stdin.flush()
        raw = self._readline_with_timeout(proc, timeout=timeout)
        if not raw:
            self._terminate_locked()
            raise MacBridgeError("LokiMacBridge exited on retry", code="eof")
        data = json.loads(raw)
        if not data.get("ok"):
            error = data.get("error") or {}
            raise MacBridgeError(
                str(error.get("message") or "LokiMacBridge error"),
                code=str(error.get("code") or "bridge_error"),
            )
        return data.get("result")


_DEFAULT_CLIENT = MacBridgeClient()


def get_client() -> MacBridgeClient:
    return _DEFAULT_CLIENT


def try_call(op: str, params: Optional[dict[str, Any]] = None, *, timeout: float = 5.0) -> tuple[bool, Any]:
    """Calls `LokiMacBridge` when enabled and available; returns `(False, None)` to trigger fallback."""
    if not is_enabled() or find_helper_binary() is None:
        return False, None
    try:
        return True, _DEFAULT_CLIENT.call(op, params, timeout=timeout)
    except MacBridgeError as exc:
        LOGGER.debug("mac_bridge.%s failed (%s): %s", op, exc.code, exc)
        return False, None


def health(*, timeout: float = 2.0) -> Optional[dict[str, Any]]:
    ok, result = try_call("health", timeout=timeout)
    return result if ok and isinstance(result, dict) else None
