from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_env_file = Path(__file__).resolve().parents[2] / ".env"
if not _env_file.exists():
    _env_file = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_env_file, override=False)
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from src.graph import telemetry  # noqa: E402
from src.graph.runner import run_graph  # noqa: E402
from src.server.warmup import warmup  # noqa: E402

_SCENARIOS = [
    (
        "tier0_skill",
        "Tier 0: Deterministic Skill (0 LLM)",
        "What's on my calendar today?",
    ),
    (
        "gui_cold",
        "Tier 2: Autonomous GUI Discovery (Calculator)",
        "Open Calculator",
    ),
    (
        "gui_replay",
        "Tier 0: Compiled Macro / Warm Cache Replay",
        "Open Calculator",
    ),
    (
        "cross_app_research",
        "Tier 2: Cross-App Web Research -> File Summary",
        "Search the web for Sunway University and save a short summary to a file",
    ),
]


def _on_step(action: str, target: str, result: str) -> None:
    print(f"    [step] {action}({target[:40]}) -> {result[:90]}")


def _on_message(kind: str, content: str) -> None:
    if kind in ("plan", "answer"):
        print(f"    [{kind}] {content[:140]}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Live autonomous execution demo for LOKI")
    parser.add_argument(
        "--only",
        default="",
        help="Comma-separated scenario IDs: tier0_skill,gui_cold,gui_replay,cross_app_research",
    )
    parser.add_argument("--no-warmup", action="store_true", help="Skip server warmup before running")
    args = parser.parse_args()

    wanted = {s.strip() for s in args.only.split(",") if s.strip()}
    scenarios = [s for s in _SCENARIOS if not wanted or s[0] in wanted]
    if not scenarios:
        parser.error("No matching scenarios selected.")

    if not args.no_warmup:
        print("Warming up LOKI inference pipeline...")
        t0 = time.perf_counter()
        warmup()
        print(f"Warmup ready in {time.perf_counter() - t0:.2f}s.\n")

    for sid, title, goal in scenarios:
        print(f"=== {title} [{sid}] ===")
        print(f"Goal: {goal}")
        outcome = run_graph(goal, on_step=_on_step, on_message=_on_message)
        trace = telemetry.last_run()
        calls = len(trace.llm_calls) if trace else 0
        elapsed = trace.total_seconds if trace else 0.0
        print(f"Result ({elapsed:.2f}s, {calls} LLM call(s)): {str(outcome.get('message', ''))[:200]}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
