from __future__ import annotations

import threading
import time
from typing import Any

from src.server import config
from src.server.config import LOGGER


def append_bounded(items: list[Any], item: Any, max_len: int) -> None:
    items.append(item)
    overflow = len(items) - max_len
    if overflow > 0:
        del items[:overflow]


def _drop(job_id: str) -> None:
    config.jobs.pop(job_id, None)
    config.job_events.pop(job_id, None)
    config.job_done_events.pop(job_id, None)
    config.job_cancel_events.pop(job_id, None)


def evict_expired_jobs(now: float | None = None) -> int:
    current = time.time() if now is None else now
    removed = 0
    with config.jobs_lock:
        for job_id, job in list(config.jobs.items()):
            finished_at = job.get("finished_at")
            if finished_at is not None and current - finished_at > config.JOB_TTL_SECONDS:
                _drop(job_id)
                removed += 1

        excess = len(config.jobs) - config.MAX_RETAINED_JOBS
        if excess > 0:
            finished = sorted(
                (j.get("finished_at"), job_id) for job_id, j in config.jobs.items() if j.get("finished_at") is not None
            )
            for _, job_id in finished[:excess]:
                _drop(job_id)
                removed += 1
    if removed:
        LOGGER.info("Evicted %d finished job(s)", removed)
    return removed


def evict_idle_embeddings(idle_seconds: float = 300.0) -> bool:
    try:
        from src.inference import embeddings

        last = embeddings.last_used_monotonic()
        if embeddings.is_embedding_loaded() and last is not None and (time.monotonic() - last) >= idle_seconds:
            return embeddings.unload_embedding_model()
    except Exception:
        LOGGER.debug("Idle embedding eviction skipped", exc_info=True)
    return False


def start_job_sweeper(interval: float | None = None) -> threading.Thread:
    period = float(interval if interval is not None else config.JOB_SWEEP_INTERVAL_SECONDS)

    def _run() -> None:
        while True:
            time.sleep(period)
            try:
                evict_expired_jobs()
                evict_idle_embeddings()
            except Exception:
                LOGGER.exception("Job sweeper failed")

    thread = threading.Thread(target=_run, daemon=True, name="loki-job-sweeper")
    thread.start()
    return thread