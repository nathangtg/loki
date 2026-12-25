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

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_env_file = Path(__file__).resolve().parents[3] / ".env"
load_dotenv(_env_file, override=False)
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from src.runtime_memory import lifetime_max_phys_footprint, memory_profile, phys_footprint
from src.runtime_policy import configure_offline_environment

configure_offline_environment()

from src.graph import config, telemetry
from src.graph.runner import run_graph
from src.inference.config import INFER_MODE

DEFAULT_GOALS = Path(__file__).resolve().parent / "benchmark_goals.json"


def _sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def _current_rss_mb() -> float:
    if sys.platform == "darwin":
        try:
            import ctypes
            import ctypes.util

            class _TaskBasicInfo(ctypes.Structure):
                _fields_ = [
                    ("suspend_count", ctypes.c_int32),
                    ("virtual_size", ctypes.c_uint64),
                    ("resident_size", ctypes.c_uint64),
                    ("user_time", ctypes.c_uint64),
                    ("system_time", ctypes.c_uint64),
                    ("policy", ctypes.c_int32),
                ]

            libc = ctypes.CDLL(ctypes.util.find_library("c"))
            info = _TaskBasicInfo()
            count = ctypes.c_uint32(ctypes.sizeof(info) // 4)
            if libc.task_info(libc.mach_task_self(), 20, ctypes.byref(info), ctypes.byref(count)) == 0:
                return info.resident_size / (1024 * 1024)
        except Exception:
            pass
    kb = _sh("ps", "-o", "rss=", "-p", str(os.getpid()))
    return int(kb) / 1024 if kb.isdigit() else 0.0


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _footprint_mb() -> float:
    value = phys_footprint()
    return round(value / (1024 * 1024), 1) if value is not None else 0.0


def _peak_footprint_mb() -> float:
    value = lifetime_max_phys_footprint()
    return round(value / (1024 * 1024), 1) if value is not None else 0.0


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
        "infer_mode": INFER_MODE,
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
        "memory_profile": memory_profile(),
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
                "prefill_ms": c.prefill_ms,
                "decode_ms": c.decode_ms,
                "evaluated_prompt_tokens": c.evaluated_prompt_tokens,
                "reused_tokens": c.reused_tokens,
                "cache_hit_ratio": c.cache_hit_ratio,
                "engine_decode_tps": c.engine_decode_tokens_per_second,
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
    all_calls = [c for r in runs for c in r["llm_calls"]]
    return {
        "runs": len(runs),
        "total": _stat([r["total_seconds"] for r in runs]),
        "stages": {n: _stat([r["stage_seconds"].get(n, 0.0) for r in runs]) for n in stage_names},
        "llm_calls_per_run": _stat([float(len(r["llm_calls"])) for r in runs]),
        "prompt_tokens_per_call": _stat(
            [float(c["prompt_tokens"]) for c in all_calls if c.get("prompt_tokens") is not None]
        ),
        "evaluated_prompt_tokens_per_call": _stat(
            [float(c["evaluated_prompt_tokens"]) for c in all_calls if c.get("evaluated_prompt_tokens") is not None]
        ),
        "completion_tokens_per_call": _stat(
            [float(c["completion_tokens"]) for c in all_calls if c.get("completion_tokens") is not None]
        ),
        "prefill_ms_per_call": _stat(
            [float(c["prefill_ms"]) for c in all_calls if c.get("prefill_ms") is not None]
        ),
        "decode_ms_per_call": _stat(
            [float(c["decode_ms"]) for c in all_calls if c.get("decode_ms") is not None]
        ),
        "engine_decode_tps": _stat(
            [float(c["engine_decode_tps"]) for c in all_calls if c.get("engine_decode_tps") is not None]
        ),
        "cache_hit_ratio": _stat(
            [float(c["cache_hit_ratio"]) * 100.0 for c in all_calls if c.get("cache_hit_ratio") is not None]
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
    http_mode = parser.add_mutually_exclusive_group()
    http_mode.add_argument("--http-fixture", action="store_true", help="Measure the authenticated HTTP path with a simulated desktop")
    http_mode.add_argument("--http-local", action="store_true", help="Measure read-only authenticated requests with the real strict offline runtime")
    args = parser.parse_args()

    wanted = {g.strip() for g in args.only.split(",") if g.strip()}
    if args.http_fixture or args.http_local:
        from scripts.benchmarks.benchmark_http import run_http_benchmark, run_local_http_benchmark

        try:
            bench = run_http_benchmark if args.http_fixture else run_local_http_benchmark
            report = bench(args.runs, wanted)
        except ValueError as exc:
            parser.error(str(exc))
        report["machine"] = _machine()
        if args.http_local:
            report["settings"] = _settings()
        report["fixture_process_rss_mb"] = {"current": _current_rss_mb(), "peak": _peak_rss_mb()}
        report["fixture_process_footprint_mb"] = {"current": _footprint_mb(), "peak": _peak_footprint_mb()}
        print(f"HTTP listener ready in {report['http_ready_ms']:.1f} ms (not a cold application launch).")
        for case, data in report["cases"].items():
            summary = data["summary"]
            print(f"{case}: {summary['verified']}/{summary['runs']} verified")
            for name, clocks in summary["clocks_ms"].items():
                print(f"  {name:<27} {clocks['p50']:.2f} / {clocks['p95']:.2f} ms ({clocks['samples']} samples)")
        if args.out:
            args.out.write_text(json.dumps(report, indent=2))
        return int(any(data["summary"]["verified"] != args.runs - 1 for data in report["cases"].values()))

    goals = json.loads(args.goals.read_text())
    if wanted:
        goals = [g for g in goals if g["id"] in wanted]
    if not goals:
        parser.error("no goals selected")
    if args.runs < 2:
        parser.error("--runs must be at least 2 (the first run is a warm-up)")

    import importlib

    from src.graph.grammars import grammar_cache_stats

    warmup_mod = importlib.import_module("src.server.warmup")

    rss_initial = _current_rss_mb()
    footprint_initial = _footprint_mb()
    warmup_stages: dict[str, dict[str, float]] = {}
    stages = [
        ("stt", warmup_mod._warmup_stt),
        ("system_tts", warmup_mod._warmup_system_tts),
        ("llm", warmup_mod._warmup_llm),
        ("apps", warmup_mod._warmup_apps),
    ]
    if os.getenv("LOKI_TTS_BACKEND", "system").strip().lower() == "kokoro":
        stages.append(("kokoro_tts", warmup_mod._warmup_tts))
    started = time.perf_counter()
    for stage_name, fn in stages:
        t_s = time.perf_counter()
        rss_before, fp_before = _current_rss_mb(), _footprint_mb()
        fn()
        rss_after, fp_after = _current_rss_mb(), _footprint_mb()
        warmup_stages[stage_name] = {
            "seconds": round(time.perf_counter() - t_s, 3),
            "rss_after_mb": round(rss_after, 1),
            "rss_delta_mb": round(rss_after - rss_before, 1),
            "footprint_after_mb": fp_after,
            "footprint_delta_mb": round(fp_after - fp_before, 1),
        }
    warmup_seconds = time.perf_counter() - started
    rss_after_warmup = _current_rss_mb()
    footprint_after_warmup = _footprint_mb()
    grammar_before = grammar_cache_stats()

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

    grammar_after = grammar_cache_stats()
    report = {
        "machine": _machine(),
        "settings": _settings(),
        "warmup_seconds": warmup_seconds,
        "warmup_stages": warmup_stages,
        "rss_mb": {
            "initial": rss_initial,
            "after_warmup": rss_after_warmup,
            "after_run": _current_rss_mb(),
            "peak": _peak_rss_mb(),
        },
        "footprint_mb": {
            "initial": footprint_initial,
            "after_warmup": footprint_after_warmup,
            "after_run": _footprint_mb(),
            "peak": _peak_footprint_mb(),
        },
        "grammar_cache_delta": {
            "hits": grammar_after["hits"] - grammar_before["hits"],
            "misses": grammar_after["misses"] - grammar_before["misses"],
            "currsize": grammar_after["currsize"],
        },
        "goals": results,
    }

    print("\n=== Summary (median / p95 over counted runs) ===")
    print(f"warmup: {warmup_seconds:.1f}s | RSS initial {rss_initial:.0f} MB -> warmup {rss_after_warmup:.0f} MB, peak {report['rss_mb']['peak']:.0f} MB")
    fp = report["footprint_mb"]
    print(f"phys_footprint: initial {fp['initial']:.0f} MB -> warmup {fp['after_warmup']:.0f} MB, peak {fp['peak']:.0f} MB")
    for sname, sdata in warmup_stages.items():
        print(
            f"    warmup.{sname:<12} {sdata['seconds']:.2f}s | +{sdata['rss_delta_mb']:.0f} MB RSS ({sdata['rss_after_mb']:.0f} MB),"
            f" +{sdata['footprint_delta_mb']:.0f} MB footprint ({sdata['footprint_after_mb']:.0f} MB)"
        )
    print(f"grammar cache delta: hits={report['grammar_cache_delta']['hits']}, misses={report['grammar_cache_delta']['misses']}")
    for gid, data in results.items():
        s = data["summary"]
        print(f"\n{gid}: total {_fmt(s['total'])}, LLM calls/run {_fmt(s['llm_calls_per_run'], '')}")
        for name, stat in s["stages"].items():
            print(f"    {name:<14} {_fmt(stat)}")
        print(f"    prompt tokens/call {_fmt(s['prompt_tokens_per_call'], '')}, eval tokens/call {_fmt(s['evaluated_prompt_tokens_per_call'], '')}, completion {_fmt(s['completion_tokens_per_call'], '')}")
        print(f"    prefill {_fmt(s['prefill_ms_per_call'], 'ms')}, decode {_fmt(s['decode_ms_per_call'], 'ms')}, speed {_fmt(s['engine_decode_tps'], ' tok/s')}, cache hit {_fmt(s['cache_hit_ratio'], '%')}")

    if args.out:
        args.out.write_text(json.dumps(report, indent=2))
        print(f"\nWrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
