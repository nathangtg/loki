from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT / "orchestration"))

from scripts.benchmarks.memory_budget import _vm_counters  # noqa: E402
from src.runtime_memory import (  # noqa: E402
    lifetime_max_phys_footprint,
    memory_profile,
    phys_footprint,
    physical_memory_bytes,
)

_NUM_PREDICT = 256
_TEMPERATURE = 0.0
_METRICS = (
    "call_ms",
    "prefill_ms",
    "decode_ms",
    "prompt_tokens",
    "evaluated_prompt_tokens",
    "reused_tokens",
    "completion_tokens",
)
_SCENARIOS = [
    (
        "type_text (search box)",
        "GOAL: Search Google for the weather in Kuala Lumpur\n"
        "CURRENT STEP: Search for weather\n\nACTIONS SO FAR:\n  (none)\n\n"
        "URL: https://www.google.com/\nTitle: Google\n\n"
        "INTERACTIVE ELEMENTS:\n"
        '[0] textarea "Search"\n'
        '[1] input:submit "Google Search"\n\n'
        "Next JSON action:",
        lambda p: p.get("action") == "type_text",
    ),
    (
        "click (nav link)",
        "GOAL: Check my timetable\nCURRENT STEP: Navigate to timetable\n\n"
        "ACTIONS SO FAR:\n  1. login → OK\n\n"
        "URL: https://izone.sunway.edu.my/dashboard\nTitle: Dashboard\n\n"
        "INTERACTIVE ELEMENTS:\n"
        '[0] a "Dashboard"\n[1] a "My Profile"\n[2] a "Finance"\n'
        '[3] a "My Timetable"\n[4] a "Exam Results"\n[5] button "Logout"\n\n'
        "Next JSON action:",
        lambda p: p.get("action") == "click" and p.get("target") == "[3]",
    ),
    (
        "open_app (native)",
        "GOAL: Open Spotify\nCURRENT STEP: Open Spotify\n\n"
        "ACTIONS SO FAR:\n  (none)\n\nURL: (no browser open)\nTitle: (none)\n\n"
        "INTERACTIVE ELEMENTS:\n(none)\n\nNext JSON action:",
        lambda p: p.get("action") == "open_app",
    ),
    (
        "done (task complete)",
        "GOAL: Find the capital of Malaysia\nCURRENT STEP: Read results\n\n"
        "ACTIONS SO FAR:\n  1. navigate google search → OK\n\n"
        "URL: https://www.google.com/search?q=capital+of+malaysia\nTitle: Google Search\n\n"
        "PAGE TEXT:\nKuala Lumpur\nCapital of Malaysia\n\n"
        'INTERACTIVE ELEMENTS:\n[0] textarea "capital of malaysia"\n\n'
        "Next JSON action:",
        lambda p: p.get("action") in ("done", "read_page"),
    ),
]


def _summary(rows: list[dict]) -> dict:
    from src.inference import telemetry

    report = {"verified": sum(row["verified"] for row in rows), "runs": len(rows)}
    for key in _METRICS:
        values = [row[key] for row in rows if row[key] is not None]
        if not values:
            report[key] = None
            continue
        p50, p95 = telemetry.summarize(values)
        report[key] = {"p50": p50, "p95": p95, "samples": len(values)}
    return report


def _command_output(*args: str) -> str | None:
    try:
        result = subprocess.run(args, cwd=_ROOT, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _version(package: str) -> str | None:
    try:
        return version(package)
    except PackageNotFoundError:
        return None


def _vm_snapshot() -> dict[str, int]:
    return _vm_counters() if sys.platform == "darwin" else {}


def _vm_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int | None]:
    return {
        key: after[key] - before[key] if key in before and key in after else None
        for key in ("pageins", "pageouts", "swapins", "swapouts")
    }


def main() -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="model", help="Display name for this run")
    parser.add_argument("--runs", type=int, default=2, help="Measured repeats per scenario, excluding one warm-up")
    parser.add_argument("--out", type=Path, help="Write detailed benchmark data as JSON")
    parser.add_argument(
        "--backend",
        choices=["llamacpp", "mlx"],
        default=None,
        help="Override LOKI_LLM_BACKEND ('llamacpp' or 'mlx')",
    )
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    load_dotenv(_ROOT / ".env", override=False)
    if args.backend:
        os.environ["LOKI_LLM_BACKEND"] = args.backend

    from src.runtime_policy import configure_offline_environment, strict_offline

    configure_offline_environment()
    from src.inference import config

    if args.backend:
        config.LLM_BACKEND = args.backend

    from src.graph.grammars import ACTION_GRAMMAR, load_grammar
    from src.graph.prompts import REASON_SYSTEM
    from src.inference import telemetry
    from src.inference.llm import call_llm, extract_json

    before_footprint = phys_footprint()
    before_vm = _vm_snapshot()
    grammar = load_grammar(ACTION_GRAMMAR)
    cold_to_first_result_ms = None
    samples: dict[str, list[dict]] = {name: [] for name, _, _ in _SCENARIOS}

    print(f"Benchmark: {args.label} ({config.LLM_BACKEND}; {args.runs} measured runs per case)", flush=True)
    for index in range(args.runs + 1):
        for name, prompt, validate in _SCENARIOS:
            with telemetry.run(name) as trace:
                t0 = time.perf_counter()
                raw = call_llm(
                    REASON_SYSTEM, prompt, num_predict=_NUM_PREDICT, temperature=_TEMPERATURE, grammar=grammar
                )
                completed = time.perf_counter()
            if cold_to_first_result_ms is None:
                cold_to_first_result_ms = (completed - started) * 1000
            call = trace.llm_calls[-1] if trace.llm_calls else None
            samples[name].append(
                {
                    "verified": bool(validate(extract_json(raw))),
                    "call_ms": (completed - t0) * 1000,
                    **{key: getattr(call, key, None) for key in _METRICS[1:]},
                }
            )
        if index == 0:
            warm_footprint = phys_footprint()
            warm_vm = _vm_snapshot()

    after_vm = _vm_snapshot()
    final_footprint = phys_footprint()
    peak_footprint = lifetime_max_phys_footprint()
    cases = {}
    passed = True
    for name, rows in samples.items():
        warmup, *measured = rows
        summary = _summary(measured)
        ok = warmup["verified"] and summary["verified"] == summary["runs"]
        passed &= ok
        ms = summary["call_ms"]
        print(
            f"  [{'PASS' if ok else 'FAIL'}] {name:24s} "
            f"p50/p95={ms['p50']:.1f}/{ms['p95']:.1f} ms  "
            f"verified={summary['verified']}/{summary['runs']} (warm-up={'pass' if warmup['verified'] else 'fail'})"
        )
        cases[name] = {"summary": summary, "warmup": warmup, "measured": measured}

    if args.out:
        model = config.MLX_MODEL_PATH if config.LLM_BACKEND == "mlx" else config.MODEL_PATH
        if config.LLM_BACKEND == "ollama":
            model = config.OLLAMA_MODEL
        report = {
            "label": args.label,
            "passed": passed,
            "machine": {
                "commit": _command_output("git", "rev-parse", "HEAD"),
                "os": platform.system(),
                "os_version": platform.mac_ver()[0] or platform.release(),
                "arch": platform.machine(),
                "cpu": _command_output("sysctl", "-n", "machdep.cpu.brand_string")
                if sys.platform == "darwin"
                else None,
                "ram_bytes": physical_memory_bytes(),
                "python": platform.python_version(),
                "packages": {pkg: _version(pkg) for pkg in ("llama-cpp-python", "mlx", "mlx-lm")},
            },
            "settings": {
                "backend": config.LLM_BACKEND,
                "model": Path(urlsplit(model).path).name or None,
                "memory_profile": memory_profile(),
                "strict_offline": strict_offline(),
                "infer_mode": config.INFER_MODE,
                "n_batch": config.N_BATCH,
                "n_ctx": config.N_CTX,
                "n_gpu_layers": config.N_GPU_LAYERS,
                "kv_cache_type": config.KV_CACHE_TYPE,
                "chat_format": config.CHAT_FORMAT,
                "mlock": config.USE_MLOCK,
                "prompt_cache_mb": config.PROMPT_CACHE_MB,
                "speculative_mode": config.SPECULATIVE_MODE,
                "lora_set": bool(config.LORA_ADAPTER_PATH),
                "draft_model_set": bool(config.DRAFT_MODEL_PATH),
                "mmproj_set": bool(config.MMPROJ_PATH),
                "max_tokens": _NUM_PREDICT,
                "temperature": _TEMPERATURE,
            },
            "cold_to_first_result_ms": cold_to_first_result_ms,
            "phys_footprint_bytes": {
                "before_model": before_footprint,
                "after_warmup": warm_footprint,
                "after_benchmark": final_footprint,
                "lifetime_peak": peak_footprint,
            },
            "vm_delta_pages": {
                "whole_run": _vm_delta(before_vm, after_vm),
                "measured_rounds": _vm_delta(warm_vm, after_vm),
            },
            "cases": cases,
        }
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
