from __future__ import annotations

import os
import threading

from src.paths import STATE_DIR
from src.runtime_memory import memory_profile, phys_footprint
from src.runtime_policy import strict_offline
from src.tools.utils import mac_bridge

_lock = threading.Lock()
_components = {name: {"state": "starting"} for name in ("text", "voice_input", "voice_output", "app_inventory")}


def _host_app_hint() -> str:
    if STATE_DIR is not None:
        return "Loki.app"
    term = (os.getenv("TERM_PROGRAM") or "").strip()
    mapping = {
        "Apple_Terminal": "Terminal",
        "iTerm.app": "iTerm",
        "vscode": "Visual Studio Code",
        "ghostty": "Ghostty",
        "WarpTerminal": "Warp",
    }
    return mapping.get(term, term) or "your Terminal app (or Loki.app)"


def set_component(name: str, *, ready: bool, detail: str | None = None) -> None:
    value = {"state": "ready" if ready else "unavailable"}
    if detail:
        value["detail"] = detail
    with _lock:
        _components[name] = value


def set_starting(name: str, detail: str) -> None:
    with _lock:
        _components[name] = {"state": "starting", "detail": detail}


def _accessibility_status() -> dict[str, str]:
    info = mac_bridge.health(timeout=1.5)
    if info is not None and isinstance(info.get("trusted"), bool):
        return (
            {"state": "ready"}
            if info["trusted"]
            else {
                "state": "unavailable",
                "detail": (
                    f"Grant Accessibility to {_host_app_hint()} in System Settings > "
                    "Privacy & Security > Accessibility, then restart LOKI."
                ),
            }
        )
    try:
        from ApplicationServices import AXIsProcessTrusted

        return (
            {"state": "ready"}
            if AXIsProcessTrusted()
            else {
                "state": "unavailable",
                "detail": (
                    f"Grant Accessibility to {_host_app_hint()} in System Settings > "
                    "Privacy & Security > Accessibility, then restart LOKI."
                ),
            }
        )
    except (ImportError, OSError):
        return {"state": "unavailable", "detail": "macOS Accessibility is not available."}


def readiness() -> tuple[int, dict]:
    accessibility = _accessibility_status()

    with _lock:
        components = dict(_components, accessibility=accessibility)
    from src.inference.llm import get_active_llm_state
    from src.server.config import get_thermal_level, loaded_models, model_idle_s

    state = components["text"]["state"]
    footprint = phys_footprint()
    active_llm = get_active_llm_state()
    return (200 if state == "ready" else 503), {
        "status": state,
        "profile": "strict_offline" if strict_offline() else "standard",
        "memory_profile": memory_profile(),
        "active_llm": {
            "backend": active_llm["backend"],
            "display_name": active_llm["display_name"],
        },
        "loaded_models": loaded_models(),
        "idle_s": model_idle_s(),
        "phys_footprint_mb": None if footprint is None else round(footprint / 2**20, 1),
        "thermal_level": get_thermal_level(),
        "components": components,
    }
