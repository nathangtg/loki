from __future__ import annotations

import contextvars
import functools
import logging
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

LOGGER = logging.getLogger("loki.telemetry")

_active: contextvars.ContextVar[Optional["RunTrace"]] = contextvars.ContextVar("loki_trace", default=None)
_current_stage: contextvars.ContextVar[str] = contextvars.ContextVar("loki_stage", default="")
_last: Optional["RunTrace"] = None
_last_lock = threading.Lock()


@dataclass
class LlmCall:
    stage: str
    seconds: float
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    prefill_ms: Optional[float] = None
    decode_ms: Optional[float] = None
    evaluated_prompt_tokens: Optional[int] = None
    reused_tokens: Optional[int] = None

    @property
    def decode_tokens_per_second(self) -> Optional[float]:
        if not self.completion_tokens or self.seconds <= 0:
            return None
        return self.completion_tokens / self.seconds

    @property
    def engine_decode_tokens_per_second(self) -> Optional[float]:
        if not self.completion_tokens or not self.decode_ms or self.decode_ms <= 0:
            return None
        return self.completion_tokens / (self.decode_ms / 1000.0)

    @property
    def prefill_tokens_per_second(self) -> Optional[float]:
        if not self.evaluated_prompt_tokens or not self.prefill_ms or self.prefill_ms <= 0:
            return None
        return self.evaluated_prompt_tokens / (self.prefill_ms / 1000.0)

    @property
    def cache_hit_ratio(self) -> Optional[float]:
        if not self.prompt_tokens or self.prompt_tokens <= 0 or self.evaluated_prompt_tokens is None:
            return None
        cached = max(0, self.prompt_tokens - self.evaluated_prompt_tokens)
        return cached / self.prompt_tokens


@dataclass
class RunTrace:
    goal: str
    stages: list[tuple[str, float]] = field(default_factory=list)
    llm_calls: list[LlmCall] = field(default_factory=list)
    total_seconds: float = 0.0

    def stage_seconds(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for name, seconds in self.stages:
            out[name] = out.get(name, 0.0) + seconds
        return out

    def unaccounted_seconds(self) -> float:
        return max(0.0, self.total_seconds - sum(s for _, s in self.stages))


def percentile(values: list[float], q: float) -> float:
    if not values:
        raise ValueError("percentile of an empty list")
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def summarize(values: list[float]) -> tuple[float, float]:
    return percentile(values, 0.5), percentile(values, 0.95)


def last_run() -> Optional[RunTrace]:
    with _last_lock:
        return _last


@contextmanager
def run(goal: str) -> Iterator[RunTrace]:
    global _last
    trace = RunTrace(goal=goal)
    token = _active.set(trace)
    started = time.perf_counter()
    try:
        yield trace
    finally:
        trace.total_seconds = time.perf_counter() - started
        _active.reset(token)
        with _last_lock:
            _last = trace
        LOGGER.info(
            "telemetry: run total=%.3fs unaccounted=%.3fs llm_calls=%d stages=%s",
            trace.total_seconds,
            trace.unaccounted_seconds(),
            len(trace.llm_calls),
            {k: round(v, 3) for k, v in trace.stage_seconds().items()},
        )


@contextmanager
def stage(name: str) -> Iterator[None]:
    stage_token = _current_stage.set(name)
    started = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - started
        _current_stage.reset(stage_token)
        trace = _active.get()
        if trace is not None:
            trace.stages.append((name, elapsed))
        LOGGER.info("telemetry: stage=%s seconds=%.3f", name, elapsed)


def timed_node(name: str, fn: Callable[[Any], Any]) -> Callable[[Any], Any]:
    @functools.wraps(fn)
    def wrapper(state: Any) -> Any:
        with stage(name):
            return fn(state)

    return wrapper


def record_llm(
    seconds: float,
    usage: Optional[dict[str, Any]] = None,
    perf: Optional[dict[str, Any]] = None,
) -> None:
    usage = usage or {}
    perf = perf or {}
    call = LlmCall(
        stage=_current_stage.get(),
        seconds=seconds,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        prefill_ms=perf.get("prefill_ms"),
        decode_ms=perf.get("decode_ms"),
        evaluated_prompt_tokens=perf.get("evaluated_prompt_tokens"),
        reused_tokens=perf.get("reused_tokens"),
    )
    trace = _active.get()
    if trace is not None:
        trace.llm_calls.append(call)
    LOGGER.info(
        "telemetry: llm stage=%s seconds=%.3f prompt_tokens=%s eval_tokens=%s completion_tokens=%s prefill_ms=%s decode_ms=%s",
        call.stage or "-",
        call.seconds,
        call.prompt_tokens,
        call.evaluated_prompt_tokens,
        call.completion_tokens,
        f"{call.prefill_ms:.1f}" if call.prefill_ms is not None else None,
        f"{call.decode_ms:.1f}" if call.decode_ms is not None else None,
    )
