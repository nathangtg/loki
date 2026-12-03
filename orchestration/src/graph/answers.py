from __future__ import annotations

import logging
import re
from typing import Any

from src.graph.config import LokiState
from src.graph.llm import call_llm

LOGGER = logging.getLogger(__name__)


_ANSWER_SEEKING_GOAL_RE = re.compile(
    r"\b(tell\s+me|fun\s+fact|what\s+is|what's|who\s+is|how\s+many|summarize|explain|read\s+.*and|find\s+out|give\s+me\s+a\s+fact)\b",
    re.IGNORECASE,
)


def goal_needs_spoken_answer(goal: str) -> bool:
    return bool(_ANSWER_SEEKING_GOAL_RE.search(goal or ""))


def synthesize_answer_or_complete(state: LokiState, history: list[dict[str, Any]]) -> str:
    from src.audio.tts.system import humanize_goal_completion

    goal = state.get("goal", "")
    page_text = (state.get("page_text") or "").strip()
    elements = (state.get("screen_elements") or "").strip()
    if goal_needs_spoken_answer(goal) and (page_text or elements):
        try:
            context = page_text[:2500] if page_text else elements[:2000]
            answer = call_llm(
                system=(
                    "You are Loki, a warm, casual, and upbeat voice assistant on macOS. "
                    "Using the on-screen page content below, directly answer the user's request "
                    "(such as selecting and telling them a specific fun fact or detail from the page) "
                    "in 1-2 short, natural spoken sentences (no markdown, no bullet points, no URLs)."
                ),
                user=f"Goal: {goal}\n\nOn-screen content:\n{context}",
                num_predict=160,
                temperature=0.2,
            ).strip()
            if answer:
                return answer
        except Exception as exc:
            LOGGER.debug("answers: synthesis failed: %s", exc)
    return humanize_goal_completion(goal, history=history)
