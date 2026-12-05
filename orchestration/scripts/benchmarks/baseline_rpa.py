"""Deterministic AppleScript/shell RPA baseline runner for the 40-task CP1 corpus."""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import Any

DEFAULT_GOALS = Path(__file__).resolve().parent / "cp1_40_tasks.json"

_STATIC_RPA_SCRIPTS: dict[str, tuple[str, list[str]]] = {
    "t1_finder_spotlight_1": ("mdfind", ["mdfind", "budget"]),
    "t1_finder_recent_2": ("shell", ["ls", "-lt", str(Path.home() / "Downloads")]),
    "t1_mail_unread_3": (
        "osascript",
        ["osascript", "-e", 'tell application "Mail" to return (unread count of inbox) as string'],
    ),
    "t1_mail_recent_4": (
        "osascript",
        [
            "osascript",
            "-e",
            'tell application "Mail" to return subject of messages 1 thru 3 of inbox',
        ],
    ),
    "t1_safari_tabs_6": (
        "osascript",
        ["osascript", "-e", 'tell application "Safari" to return URL of current tab of front window'],
    ),
    "t1_safari_search_7": (
        "osascript",
        [
            "osascript",
            "-e",
            'tell application "Safari" to open location "https://www.google.com/search?q=Python+asyncio"',
        ],
    ),
    "t1_notes_list_8": (
        "osascript",
        ["osascript", "-e", 'tell application "Notes" to return name of every note'],
    ),
    "t1_notes_create_9": (
        "osascript",
        [
            "osascript",
            "-e",
            'tell application "Notes" to make new note at folder "Notes" with properties {body:"<h1>LOKI_Test_Note</h1><p>hello world</p>"}',
        ],
    ),
    "t1_vscode_open_10": ("open", ["open", "-a", "Visual Studio Code"]),
}


def run_task(task: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    task_id = task["id"]
    if task_id not in _STATIC_RPA_SCRIPTS:
        return {
            "id": task_id,
            "tier": task.get("tier"),
            "app": task.get("app"),
            "status": "unsupported_by_static_rpa",
            "seconds": 0.0,
            "output": "Requires semantic/GUI reasoning outside static AppleScript RPA.",
        }

    kind, cmd = _STATIC_RPA_SCRIPTS[task_id]
    if dry_run:
        return {
            "id": task_id,
            "tier": task.get("tier"),
            "app": task.get("app"),
            "status": "dry_run",
            "kind": kind,
            "seconds": 0.0,
            "output": " ".join(cmd),
        }

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        dt = time.perf_counter() - t0
        ok = proc.returncode == 0
        return {
            "id": task_id,
            "tier": task.get("tier"),
            "app": task.get("app"),
            "status": "ok" if ok else "error",
            "kind": kind,
            "seconds": round(dt, 4),
            "output": (proc.stdout if ok else proc.stderr).strip()[:200],
        }
    except Exception as exc:
        return {
            "id": task_id,
            "tier": task.get("tier"),
            "app": task.get("app"),
            "status": "error",
            "kind": kind,
            "seconds": round(time.perf_counter() - t0, 4),
            "output": str(exc)[:200],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goals", type=Path, default=DEFAULT_GOALS)
    parser.add_argument("--only", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    tasks = json.loads(args.goals.read_text())
    wanted = {x.strip() for x in args.only.split(",") if x.strip()}
    if wanted:
        tasks = [t for t in tasks if t["id"] in wanted]

    results = [run_task(t, dry_run=args.dry_run) for t in tasks]
    supported = sum(1 for r in results if r["status"] in ("ok", "dry_run"))
    print(f"RPA Baseline: {supported}/{len(results)} tasks covered by static scripts")

    if args.out:
        args.out.write_text(json.dumps({"results": results}, indent=2))
        print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
