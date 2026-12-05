"""Cloud-VLM screenshot-loop baseline runner for the 40-task CP1 corpus."""
from __future__ import annotations

import argparse
import base64
import json
import os
import time
from pathlib import Path
from typing import Any

import requests

DEFAULT_GOALS = Path(__file__).resolve().parent / "cp1_40_tasks.json"
_SYSTEM_PROMPT = (
    "You are a macOS GUI automation agent. Given a screenshot and goal, reply with ONE JSON action: "
    '{"action":"click","x":int,"y":int} | {"action":"type","text":str} | '
    '{"action":"key","combo":str} | {"action":"done","summary":str} | {"action":"fail","reason":str}.'
)


def _capture_screen_b64() -> str:
    import io
    import mss
    from PIL import Image

    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        img.thumbnail((1280, 800))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _call_openai_vlm(model: str, api_key: str, goal: str, img_b64: str) -> dict[str, Any]:
    resp = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "max_tokens": 256,
            "temperature": 0.0,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"Goal: {goal}"},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    ],
                },
            ],
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    return {"raw": content, "usage": data.get("usage", {})}


def run_task(task: dict[str, Any], model: str, max_steps: int, dry_run: bool) -> dict[str, Any]:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if dry_run or not api_key:
        reason = "dry_run" if dry_run else "missing_OPENAI_API_KEY"
        return {"id": task["id"], "tier": task.get("tier"), "status": reason, "steps": 0, "seconds": 0.0}

    import pyautogui

    t0 = time.perf_counter()
    steps = 0
    final_status = "max_steps"
    for _ in range(max_steps):
        steps += 1
        img_b64 = _capture_screen_b64()
        res = _call_openai_vlm(model, api_key, task["goal"], img_b64)
        try:
            act = json.loads(res["raw"])
        except Exception:
            final_status = "invalid_json"
            break
        kind = act.get("action")
        if kind == "done":
            final_status = "ok"
            break
        if kind == "fail":
            final_status = "fail"
            break
        if kind == "click" and "x" in act and "y" in act:
            pyautogui.click(int(act["x"]), int(act["y"]))
        elif kind == "type" and "text" in act:
            pyautogui.write(str(act["text"]))
        elif kind == "key" and "combo" in act:
            pyautogui.hotkey(*str(act["combo"]).split("+"))
        time.sleep(0.5)

    return {
        "id": task["id"],
        "tier": task.get("tier"),
        "status": final_status,
        "steps": steps,
        "seconds": round(time.perf_counter() - t0, 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goals", type=Path, default=DEFAULT_GOALS)
    parser.add_argument("--only", default="")
    parser.add_argument("--model", default="gpt-4o-mini")
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    tasks = json.loads(args.goals.read_text())
    wanted = {x.strip() for x in args.only.split(",") if x.strip()}
    if wanted:
        tasks = [t for t in tasks if t["id"] in wanted]

    results = [run_task(t, args.model, args.max_steps, args.dry_run) for t in tasks]
    print(f"Cloud-VLM Baseline ({args.model}): processed {len(results)} tasks")
    if args.out:
        args.out.write_text(json.dumps({"model": args.model, "results": results}, indent=2))
        print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
