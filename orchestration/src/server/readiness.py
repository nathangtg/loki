from __future__ import annotations

import threading

from src.runtime_memory import memory_profile
from src.runtime_policy import strict_offline

_lock = threading.Lock()
_components = {
    name: {"state": "starting"}
    for name in ("text", "voice_input", "voice_output", "app_inventory")
}


def set_component(name: str, *, ready: bool, detail: str | None = None) -> None:
    value = {"state": "ready" if ready else "unavailable"}
    if detail:
        value["detail"] = detail
    with _lock:
        _components[name] = value


def readiness() -> tuple[int, dict]:
    try:
        from ApplicationServices import AXIsProcessTrusted

        accessibility = {"state": "ready"} if AXIsProcessTrusted() else {
            "state": "unavailable",
            "detail": "Grant Accessibility to the process running orchestration for local screen inspection.",
        }
    except (ImportError, OSError):
        accessibility = {"state": "unavailable", "detail": "macOS Accessibility is not available."}

    with _lock:
        components = dict(_components, accessibility=accessibility)
    state = components["text"]["state"]
    return (200 if state == "ready" else 503), {
        "status": state,
        "profile": "strict_offline" if strict_offline() else "standard",
        "memory_profile": memory_profile(),
        "components": components,
    }
