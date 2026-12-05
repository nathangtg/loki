"""Compatibility re-export of ``src.inference.telemetry``."""

from src.inference.telemetry import (  # noqa: F401
    LOGGER,
    LlmCall,
    RunTrace,
    _active,
    _current_stage,
    _last,
    _last_lock,
    last_run,
    percentile,
    record_llm,
    run,
    stage,
    summarize,
    timed_node,
)
