from __future__ import annotations

from src.skills.base import Skill, SkillIntent
from src.skills.registry import (
    register_skill,
    all_skills,
    find_skill_for_app,
    find_skill_by_name,
    discover_skill_for_app,
    describe_all_skills,
    ensure_builtin_skills_loaded,
    iter_goal_matches,
)

__all__ = [
    "Skill",
    "SkillIntent",
    "register_skill",
    "all_skills",
    "find_skill_for_app",
    "find_skill_by_name",
    "discover_skill_for_app",
    "describe_all_skills",
    "ensure_builtin_skills_loaded",
    "iter_goal_matches",
]
