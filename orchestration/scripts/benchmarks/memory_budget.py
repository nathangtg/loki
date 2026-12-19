"""Samples the combined phys_footprint of the orchestration server and LokiOrb.

Attach to a running `make dev` (or Loki.app + server) and either watch while you drive LOKI by hand,
or let the script drive it over the authenticated local API:

    uv run --frozen python scripts/benchmarks/memory_budget.py --watch 120 --out /tmp/mem.json
    uv run --frozen python scripts/benchmarks/memory_budget.py --drive --voice-wav cmd.wav --out /tmp/mem.json
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.runtime_memory import lifetime_max_phys_footprint, memory_profile, phys_footprint, physical_memory_bytes

DEFAULT_GOALS = Path(__file__).resolve().parent / "benchmark_goals.json"
_MB = 1024 * 1024
_PCM_PACKET_SAMPLES = 1_600


def _pgrep(*args: str) -> int | None:
    out = subprocess.run(["pgrep", *args], capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


def _server_pid() -> int | None:
    """The python interpreter running server.py, skipping the `uv run`/`make dev` wrapper.

    `pgrep -f "server.py --port"` also matches the `uv run --frozen python server.py …`
    parent, whose footprint is ~1 MB. Pick the first candidate that is not that wrapper.
    """
    out = subprocess.run(["pgrep", "-f", r"server\.py --port"], capture_output=True, text=True).stdout.split()
    for pid_str in out:
        cmd = subprocess.run(["ps", "-o", "command=", "-p", pid_str], capture_output=True, text=True).stdout
        if "uv run" not in cmd:
            return int(pid_str)
    return None


def _descendants(root: int) -> list[int]:
    found: list[int] = []
    queue = [root]
    while queue and len(found) < 128:
        out = subprocess.run(["pgrep", "-P", str(queue.pop())], capture_output=True, text=True).stdout.split()
        children = [int(p) for p in out]
        found.extend(children)
        queue.extend(children)
    return found


def _worker_footprint(runtime_pid: int) -> int:
    """Summed footprint of the llama-server workers loki-runtime currently supervises (0 when asleep)."""
    total = 0
    for pid in _descendants(runtime_pid):
        comm = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True).stdout
        if "llama-server" in comm:
            total += phys_footprint(pid) or 0
    return total


def _vm_counters() -> dict[str, int]:
    out = subprocess.run(["vm_stat"], capture_output=True, text=True).stdout
    counters: dict[str, int] = {}
    for key in ("Pageins", "Pageouts", "Swapins", "Swapouts"):
        m = re.search(rf"^{key}:\s+(\d+)", out, re.MULTILINE)
        if m:
            counters[key.lower()] = int(m.group(1))
    return counters


class _Sampler(threading.Thread):
    def __init__(self, pids: dict[str, int], interval: float, worker_root: int | None = None) -> None:
        super().__init__(daemon=True)
        self.pids = pids
        self.interval = interval
        self.worker_root = worker_root
        self.samples: list[dict[str, Any]] = []
        self._halt = threading.Event()

    def run(self) -> None:
        start = time.monotonic()
        while not self._halt.is_set():
            row: dict[str, Any] = {"t": round(time.monotonic() - start, 3)}
            for name, pid in self.pids.items():
                row[name] = phys_footprint(pid)
            if self.worker_root:
                row["workers"] = _worker_footprint(self.worker_root)
            self.samples.append(row)
            self._halt.wait(self.interval)

    def stop(self) -> None:
        self._halt.set()
        self.join()


class _Client:
    def __init__(self, port: int, token: str) -> None:
        self.port = port
        self.token = token

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        content_type: str = "application/json",
        extra: dict[str, str] | None = None,
        timeout: float = 30,
    ) -> tuple[int, dict[str, Any]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {
            "Host": f"127.0.0.1:{self.port}",
            "Authorization": f"Bearer {self.token}",
            "Content-Type": content_type,
        }
        headers.update(extra or {})
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read() or b"{}")
        finally:
            conn.close()


def _run_goal(client: _Client, goal: str, timeout_s: float) -> str:
    status, data = client.request("POST", "/assist", json.dumps({"command": goal}).encode())
    if status != 202:
        return f"rejected ({status})"
    job_id = data["job_id"]
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        _, job = client.request("GET", f"/result/{job_id}?wait_ms=1000")
        if job.get("question"):
            client.request("POST", f"/reply/{job_id}", json.dumps({"reply": "cancel"}).encode())
        if job.get("status") in ("done", "error"):
            return str(job.get("status"))
    client.request("POST", "/cancel", b"{}")
    return "timeout"


def _run_voice(client: _Client, wav: Path, timeout_s: float) -> str:
    import numpy as np

    from src.voice.wav_utils import read_wav_as_16k_mono_f32

    pcm = np.asarray(read_wav_as_16k_mono_f32(wav), dtype="<f4")
    status, data = client.request("POST", "/voice/session", json.dumps({"activation_source": "push_to_talk"}).encode())
    if status != 201:
        return f"rejected ({status})"
    sid = data["session_id"]
    seq = 0
    for i in range(0, len(pcm), _PCM_PACKET_SAMPLES):
        client.request(
            "POST",
            f"/voice/session/{sid}/audio?seq={seq}&final=0",
            pcm[i : i + _PCM_PACKET_SAMPLES].tobytes(),
            "application/octet-stream",
        )
        seq += 1
    client.request("POST", f"/voice/session/{sid}/audio?seq={seq}&final=1", b"", "application/octet-stream", timeout=60)

    audio_cursor = 0
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        _, frames = client.request("GET", f"/voice/session/{sid}/audio?after={audio_cursor}&limit=20")
        audio_cursor = frames.get("cursor", audio_cursor)
        if frames.get("closed") or frames.get("state") in ("done", "error", "cancelled"):
            return str(frames.get("state"))
        time.sleep(0.1)
    client.request("POST", f"/voice/session/{sid}/cancel", b"{}")
    return "timeout"


def _mb(value: int | None) -> float | None:
    return None if value is None else round(value / _MB, 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Combined phys_footprint budget check for LOKI")
    parser.add_argument("--server-pid", type=int, default=None)
    parser.add_argument("--orb-pid", type=int, default=None)
    parser.add_argument(
        "--runtime-pid",
        type=int,
        default=None,
        help="loki-runtime pid; also counts the llama-server workers it supervises (auto-detected)",
    )
    parser.add_argument("--port", type=int, default=9820)
    parser.add_argument("--interval", type=float, default=0.2, help="Sampling interval in seconds")
    parser.add_argument("--watch", type=float, default=0.0, help="Only sample for this many seconds")
    parser.add_argument("--drive", action="store_true", help="Run benchmark goals through /assist")
    parser.add_argument("--goals", type=Path, default=DEFAULT_GOALS)
    parser.add_argument("--only", default="", help="Comma-separated goal ids to run")
    parser.add_argument("--voice-wav", type=Path, default=None, help="Spoken command WAV for STT + server TTS")
    parser.add_argument("--goal-timeout", type=float, default=180.0)
    parser.add_argument("--budget-mb", type=float, default=4500.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    if not args.watch and not args.drive and not args.voice_wav:
        parser.error("pass --watch SECONDS, --drive, and/or --voice-wav")

    pids = {
        "server": args.server_pid or _server_pid(),
        "orb": args.orb_pid or _pgrep("-x", "LokiOrb"),
        "runtime": args.runtime_pid or _pgrep("-x", "loki-runtime"),
    }
    pids = {k: v for k, v in pids.items() if v}
    if "server" not in pids:
        parser.error("orchestration server not found; pass --server-pid")
    if "orb" not in pids:
        print("warning: LokiOrb not found; measuring the server only", file=sys.stderr)

    vm_before = _vm_counters()
    sampler = _Sampler(pids, args.interval, worker_root=pids.get("runtime"))
    names = [*pids, *(["workers"] if "runtime" in pids else [])]
    sampler.start()
    outcomes: dict[str, str] = {}
    try:
        if args.drive or args.voice_wav:
            from src.server.local_auth import load_local_api_token

            client = _Client(args.port, load_local_api_token(os.environ.get("LOKI_API_TOKEN")))
            if args.drive:
                wanted = {g.strip() for g in args.only.split(",") if g.strip()}
                for item in json.loads(args.goals.read_text()):
                    if wanted and item["id"] not in wanted:
                        continue
                    outcomes[item["id"]] = _run_goal(client, item["goal"], args.goal_timeout)
                    print(f"{item['id']}: {outcomes[item['id']]}")
            if args.voice_wav:
                outcomes["voice"] = _run_voice(client, args.voice_wav, args.goal_timeout)
                print(f"voice: {outcomes['voice']}")
        if args.watch:
            time.sleep(args.watch)
    finally:
        sampler.stop()
    vm_after = _vm_counters()

    combined = [sum(row.get(n) or 0 for n in names) for row in sampler.samples]
    peak_idx = max(range(len(combined)), key=combined.__getitem__) if combined else None
    lifetime = {n: lifetime_max_phys_footprint(pid) for n, pid in pids.items()}
    report: dict[str, Any] = {
        "machine_ram_gb": round(physical_memory_bytes() / 1024**3, 1),
        "memory_profile": memory_profile(),
        "pids": pids,
        "outcomes": outcomes,
        "peak_mb": {n: _mb(max((row.get(n) or 0) for row in sampler.samples)) for n in names},
        "combined_peak_mb": _mb(combined[peak_idx]) if peak_idx is not None else None,
        "combined_peak_at_s": sampler.samples[peak_idx]["t"] if peak_idx is not None else None,
        "lifetime_max_mb": {n: _mb(v) for n, v in lifetime.items()},
        "lifetime_max_sum_mb": _mb(sum(v or 0 for v in lifetime.values())),
        "vm_delta": {k: vm_after.get(k, 0) - vm_before.get(k, 0) for k in vm_after},
        "budget_mb": args.budget_mb,
        "samples": sampler.samples,
    }
    within = report["combined_peak_mb"] is not None and report["combined_peak_mb"] <= args.budget_mb
    report["within_budget"] = within

    print(f"profile={report['memory_profile']} ram={report['machine_ram_gb']} GB")
    print(f"peak per process (MB): {report['peak_mb']}")
    print(
        f"combined peak: {report['combined_peak_mb']} MB at t={report['combined_peak_at_s']}s "
        f"(budget {args.budget_mb:.0f} MB) -> {'OK' if within else 'OVER'}"
    )
    print(f"lifetime max per process (MB): {report['lifetime_max_mb']} (sum {report['lifetime_max_sum_mb']})")
    print(f"vm_stat delta: {report['vm_delta']}")
    if args.out:
        args.out.write_text(json.dumps(report, indent=2))
        print(f"Wrote {args.out}")
    return 0 if within else 1


if __name__ == "__main__":
    raise SystemExit(main())
