from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_env_file = Path(__file__).resolve().parent.parent.parent / ".env"
load_dotenv(_env_file, override=False)
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from src.graph import config, telemetry
from src.graph.runner import run_graph

DEFAULT_GOALS = Path(__file__).resolve().parent / "benchmark_goals.json"


def _sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def _current_rss_mb() -> float:
    kb = _sh("ps", "-o", "rss=", "-p", str(os.getpid()))
    return int(kb) / 1024 if kb.isdigit() else 0.0


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _machine() -> dict[str, Any]:
    mem = _sh("sysctl", "-n", "hw.memsize")
    return {
        "platform": platform.platform(),
        "macos": platform.mac_ver()[0],
        "arch": platform.machine(),
        "model": _sh("sysctl", "-n", "hw.model"),
        "cpu": _sh("sysctl", "-n", "machdep.cpu.brand_string"),
        "ram_gb": round(int(mem) / 1024**3, 1) if mem.isdigit() else None,
        "commit": _sh("git", "rev-parse", "--short", "HEAD"),
    }


def _settings() -> dict[str, Any]:
    return {
        "backend": config.LLM_BACKEND,
        "model": os.path.basename(config.MODEL_PATH),
        "mmproj_set": bool(config.MMPROJ_PATH),
        "n_ctx": config.N_CTX,
        "n_batch": config.N_BATCH,
        "n_gpu_layers": config.N_GPU_LAYERS,
        "kv_cache_type": config.KV_CACHE_TYPE,
        "mlock": config.USE_MLOCK,
        "prompt_cache_mb": config.PROMPT_CACHE_MB,
        "speculative_mode": config.SPECULATIVE_MODE,
        "terse_system": config.TERSE_SYSTEM_ENABLED,
        "tts_backend": os.getenv("LOKI_TTS_BACKEND", "system"),
    }


def _trace_to_dict(trace: telemetry.RunTrace) -> dict[str, Any]:
    return {
        "total_seconds": trace.total_seconds,
        "unaccounted_seconds": trace.unaccounted_seconds(),
        "stage_seconds": trace.stage_seconds(),
        "llm_calls": [
            {
                "stage": c.stage,
                "seconds": c.seconds,
                "prompt_tokens": c.prompt_tokens,
                "completion_tokens": c.completion_tokens,
            }
            for c in trace.llm_calls
        ],
    }


def _stat(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    median, p95 = telemetry.summarize(values)
    return {"median": median, "p95": p95}


def _summarize_goal(runs: list[dict[str, Any]]) -> dict[str, Any]:
    stage_names = sorted({name for r in runs for name in r["stage_seconds"]})
    return {
        "runs": len(runs),
        "total": _stat([r["total_seconds"] for r in runs]),
        "stages": {n: _stat([r["stage_seconds"].get(n, 0.0) for r in runs]) for n in stage_names},
        "llm_calls_per_run": _stat([float(len(r["llm_calls"])) for r in runs]),
        "prompt_tokens_per_call": _stat(
            [float(c["prompt_tokens"]) for r in runs for c in r["llm_calls"] if c["prompt_tokens"] is not None]
        ),
        "completion_tokens_per_call": _stat(
            [float(c["completion_tokens"]) for r in runs for c in r["llm_calls"] if c["completion_tokens"] is not None]
        ),
    }


def _fmt(stat: dict[str, float] | None, unit: str = "s") -> str:
    return "-" if stat is None else f"{stat['median']:.2f}{unit} / {stat['p95']:.2f}{unit}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Per-stage latency and memory benchmark for the Loki pipeline")
    parser.add_argument("--goals", type=Path, default=DEFAULT_GOALS, help="JSON list of {id, goal, route}")
    parser.add_argument("--only", default="", help="Comma-separated goal ids to run")
    parser.add_argument("--runs", type=int, default=4, help="Runs per goal; the first is a warm-up and is not counted")
    parser.add_argument("--out", type=Path, default=None, help="Write full results as JSON to this path")
    args = parser.parse_args()

    goals = json.loads(args.goals.read_text())
    wanted = {g.strip() for g in args.only.split(",") if g.strip()}
    if wanted:
        goals = [g for g in goals if g["id"] in wanted]
    if not goals:
        parser.error("no goals selected")
    if args.runs < 2:
        parser.error("--runs must be at least 2 (the first run is a warm-up)")

    from src.server.warmup import warmup

    started = time.perf_counter()
    warmup()
    warmup_seconds = time.perf_counter() - started
    rss_after_warmup = _current_rss_mb()

    results: dict[str, Any] = {}
    for item in goals:
        print(f"\n[{item['id']}] {item['goal']}  ({item['route']})")
        runs: list[dict[str, Any]] = []
        for i in range(args.runs):
            outcome = run_graph(item["goal"])
            trace = telemetry.last_run()
            entry = _trace_to_dict(trace)
            entry["status"] = outcome.get("status")
            entry["warmup_run"] = i == 0
            runs.append(entry)
            print(f"  run {i + 1}: {trace.total_seconds:.2f}s, {len(trace.llm_calls)} LLM call(s)" + ("  (warm-up)" if i == 0 else ""))
        counted = [r for r in runs if not r["warmup_run"]]
        results[item["id"]] = {"goal": item["goal"], "route": item["route"], "summary": _summarize_goal(counted), "raw": runs}

    report = {
        "machine": _machine(),
        "settings": _settings(),
        "warmup_seconds": warmup_seconds,
        "rss_mb": {
            "after_warmup": rss_after_warmup,
            "after_run": _current_rss_mb(),
            "peak": _peak_rss_mb(),
        },
        "goals": results,
    }

    print("\n=== Summary (median / p95 over counted runs) ===")
    print(f"warmup: {warmup_seconds:.1f}s | RSS after warmup {rss_after_warmup:.0f} MB, peak {report['rss_mb']['peak']:.0f} MB")
    for gid, data in results.items():
        s = data["summary"]
        print(f"\n{gid}: total {_fmt(s['total'])}, LLM calls/run {_fmt(s['llm_calls_per_run'], '')}")
        for name, stat in s["stages"].items():
            print(f"    {name:<14} {_fmt(stat)}")
        print(f"    prompt tokens/call {_fmt(s['prompt_tokens_per_call'], '')}, completion tokens/call {_fmt(s['completion_tokens_per_call'], '')}")

    if args.out:
        args.out.write_text(json.dumps(report, indent=2))
        print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
