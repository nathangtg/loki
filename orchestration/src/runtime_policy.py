from __future__ import annotations

import os

_STRICT_OFFLINE = os.getenv("LOKI_OFFLINE_STRICT", "0").strip().lower() in ("1", "true", "yes")
OFFLINE_BLOCKED = "Strict offline mode does not allow this operation. Restart without it for network or app automation tasks."

_LOCAL_SKILLS = {
    "system_control": frozenset({"get_system_volume", "set_system_volume", "set_mute"}),
}
LOCAL_GRAPH_ACTIONS = frozenset({"read_page", "ask_user", "done", "fail"})


class OfflinePolicyError(RuntimeError):
    pass


def strict_offline() -> bool:
    return _STRICT_OFFLINE


def configure_offline_environment() -> None:
    if strict_offline():
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")


def reject_network_in_offline() -> None:
    if strict_offline():
        raise OfflinePolicyError(OFFLINE_BLOCKED)


def enforce_skill_policy(skill: str, intent: str) -> None:
    if strict_offline() and intent not in _LOCAL_SKILLS.get(skill, ()):
        raise OfflinePolicyError(OFFLINE_BLOCKED)
