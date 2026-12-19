from __future__ import annotations

from src.graph import prompts


def test_all_system_prompts_share_the_common_preamble():
    names = (
        "PLAN_SYSTEM",
        "AUTOMATION_PLAN_SYSTEM",
        "SKILL_ROUTE_SYSTEM",
        "STEP_ROUTE_SYSTEM",
        "REASON_SYSTEM",
        "TERSE_REASON_SYSTEM",
        "REFLECT_SYSTEM",
        "FILE_CLASSIFY_SYSTEM",
    )
    preamble = prompts.SHARED_SYSTEM_PREAMBLE
    assert preamble.strip(), "shared preamble must not be empty"
    for name in names:
        value = getattr(prompts, name)
        assert value.startswith(preamble), f"{name} does not start with the shared preamble"