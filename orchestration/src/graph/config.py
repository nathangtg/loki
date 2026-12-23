from __future__ import annotations

import os
from typing import Any

from typing_extensions import TypedDict

from src.inference.config import (  # noqa: F401
    CHAT_FORMAT,
    DRAFT_MODEL_PATH,
    KV_CACHE_TYPE,
    LLM_BACKEND,
    LORA_ADAPTER_PATH,
    MEMORY_PROFILE,
    MLX_MODEL_PATH,
    MMPROJ_PATH,
    MODEL_PATH,
    N_BATCH,
    N_CTX,
    N_GPU_LAYERS,
    PROMPT_CACHE_MB,
    PROMPT_COMPRESSION_ENABLED,
    PROMPT_LOOKUP_NGRAM,
    PROMPT_LOOKUP_NUM_PRED,
    SPECULATIVE_MODE,
    SPECULATIVE_UI_GATE,
    TERSE_SYSTEM_ENABLED,
    USE_MLOCK,
)

MAX_TURNS = 25

HISTORY_KEEP_RECENT = int(os.getenv("LOKI_HISTORY_KEEP_RECENT", "4"))
HISTORY_SUMMARY_MAX_CHARS = int(os.getenv("LOKI_HISTORY_SUMMARY_MAX_CHARS", "600"))


class Action(TypedDict, total=False):
    action: str
    url: str
    target: str
    selector: str
    text: str
    combo: str
    direction: str
    name: str
    query: str
    description: str
    destination: str
    summary: str
    reason: str
    question: str
    seconds: int


class HistoryEntry(TypedDict, total=False):
    action: str
    target: str
    result: str
    url: str
    selector: str
    text: str


class Finding(TypedDict, total=False):
    type: str
    query_or_url: str
    content: str


class LokiState(TypedDict, total=False):
    goal: str
    on_step: Any
    on_message: Any
    ask_user: Any
    ask_approval: Any
    cancel_event: Any

    plan: list[str]
    plan_step: int
    plan_reasoning: str
    step_statuses: list[str]

    turn: int
    history: list[HistoryEntry]
    next_action: Action
    done: bool
    user_answer: str

    current_url: str
    page_title: str
    page_text: str
    screen_elements: str
    screenshot_b64: str
    _locator_map: dict
    _element_coords_map: dict
    _element_snapshots: dict
    _prev_locators: list[str]
    ui_delta_summary: str

    findings: list[Finding]

    step_routed: bool

    installed_apps: list[str]
    shortcuts_raw: str
    browser_launched: bool
    _opened_app_name: str

    session_context: str

    result: str
    error: str
