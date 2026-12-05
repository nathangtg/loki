from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime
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


@dataclass(frozen=True)
class DemoScenario:
    id: str
    title: str
    goal_template: str


_SCENARIOS: tuple[DemoScenario, ...] = (
    DemoScenario(
        id="web_eu_sovereignty",
        title="Web Search -> Read -> Notes (EU Digital Sovereignty)",
        goal_template=(
            "Search Safari for European Digital Sovereignty open source, read the top result, "
            "and create a note in Notes called 'LOKI EU Research {tag}' with a 3-bullet summary"
        ),
    ),
    DemoScenario(
        id="web_local_ai",
        title="Web Search -> Read -> Notes (Local LLM on Apple Silicon)",
        goal_template=(
            "Search Safari for local LLM inference on Apple Silicon, read the page, "
            "and create a note in Notes called 'LOKI Local AI {tag}' with key takeaways"
        ),
    ),
    DemoScenario(
        id="spotlight_pdf_note",
        title="Spotlight Search -> Read PDF -> Notes",
        goal_template=(
            "Search Spotlight for a PDF file, read its text, and create a note in Notes "
            "called 'LOKI PDF Summary {tag}' with the main points"
        ),
    ),
    DemoScenario(
        id="daily_briefing_note",
        title="Calendar & Mail Read -> Briefing Note",
        goal_template=(
            "Check what is on my calendar today and how many unread emails I have, "
            "then create a note in Notes called 'LOKI Daily Briefing {tag}' summarizing both"
        ),
    ),
    DemoScenario(
        id="downloads_plan_note",
        title="Downloads Inspection -> Organization Plan Note",
        goal_template=(
            "Inspect my Downloads folder without moving any files, and create a note in Notes "
            "called 'LOKI Downloads Plan {tag}' with a suggested organization plan"
        ),
    ),
)


def _on_step(action: str, target: str, result: str) -> None:
    print(f"    [step] {action}({target[:40]}) -> {result[:90]}")


def _on_message(kind: str, content: str) -> None:
    if kind in ("plan", "answer"):
        print(f"    [{kind}] {content[:140]}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run 5 autonomous search -> read -> write-note demo workflows with LOKI",
    )
    parser.add_argument(
        "--only",
        default="",
        help="Comma-separated scenario IDs to run (use --list to see all IDs)",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available demo scenarios and exit without running",
    )
    parser.add_argument(
        "--no-warmup",
        action="store_true",
        help="Skip model warmup before running scenarios",
    )
    parser.add_argument(
        "--tag",
        default=datetime.now().strftime("%Y%m%d-%H%M"),
        help="Suffix added to generated Apple Notes titles to avoid collisions",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional path to write a JSON summary of all scenario runs",
    )
    args = parser.parse_args()

    if args.list:
        for s in _SCENARIOS:
            print(f"{s.id:22s}  {s.title}")
        return 0

    wanted = {s.strip() for s in args.only.split(",") if s.strip()}
    scenarios = [s for s in _SCENARIOS if not wanted or s.id in wanted]
    if not scenarios:
        available = ", ".join(s.id for s in _SCENARIOS)
        parser.error(f"No matching scenarios selected. Available: {available}")

    if not args.no_warmup:
        print("Warming up LOKI inference pipeline...")
        t0 = time.perf_counter()
        warmup()
        print(f"Warmup ready in {time.perf_counter() - t0:.2f}s.\n")

    results: list[dict[str, object]] = []
    for scenario in scenarios:
        goal = scenario.goal_template.format(tag=args.tag)
        print(f"=== {scenario.title} [{scenario.id}] ===")
        print(f"Goal: {goal}")
        outcome = run_graph(goal, on_step=_on_step, on_message=_on_message)
        trace = telemetry.last_run()
        calls = len(trace.llm_calls) if trace else 0
        elapsed = trace.total_seconds if trace else 0.0
        message = str(outcome.get("message", ""))
        print(f"Result ({elapsed:.2f}s, {calls} LLM call(s)): {message[:200]}\n")

        results.append(
            {
                **asdict(scenario),
                "goal": goal,
                "elapsed_seconds": round(elapsed, 3),
                "llm_calls": calls,
                "ok": bool(outcome.get("ok", True)),
                "message": message,
            }
        )

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"Saved JSON summary to {args.json_out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
