from __future__ import annotations

import argparse
import http.client
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.benchmarks import benchmark_models as base  # noqa: E402
from src.runtime_memory import lifetime_max_phys_footprint  # noqa: E402


def _request(socket_path: str, route: str, payload: dict | None = None, *, timeout: float = 120) -> tuple[int, dict]:
    from src.inference.sidecar_client import _UnixHTTPConnection

    conn = _UnixHTTPConnection(socket_path, timeout)
    try:
        if payload is None:
            conn.request("GET", route)
        else:
            conn.request("POST", route, json.dumps(payload), {"Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read()
        data = json.loads(body) if response.status == 200 else {}
        if not isinstance(data, dict):
            raise RuntimeError("Native server did not return a JSON object")
        return response.status, data
    finally:
        conn.close()


@contextmanager
def _server(binary: str, model: str, threads: tuple[int, int]):
    # macOS limits Unix-socket paths to 103 bytes; a private directory also confines access.
    with TemporaryDirectory(prefix="loki-native-", dir="/tmp") as directory:
        socket_path = str(Path(directory) / "llm.sock")
        args = [
            binary,
            "--model",
            model,
            "--host",
            socket_path,
            "--no-webui",
            "--no-slots",
            "-c",
            "4096",
            "-b",
            "512",
            "-ub",
            "512",
            "-ngl",
            "all",
            "-np",
            "1",
            "--flash-attn",
            "on",
            "--cache-type-k",
            "q8_0",
            "--cache-type-v",
            "q8_0",
            "--mlock",
            "--swa-full",
            "--no-warmup",
            "--no-cache-idle-slots",
            "--cache-ram",
            "0",
            "--ctx-checkpoints",
            "0",
            "-t",
            str(threads[0]),
            "-tb",
            str(threads[1]),
            "--verbosity",
            "2",
        ]
        started = time.perf_counter()
        with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, env={"LC_ALL": "C"}) as worker:
            try:
                while time.perf_counter() - started < 120 and worker.poll() is None:
                    try:
                        status, _ = _request(socket_path, "/health", timeout=1)
                    except (OSError, http.client.HTTPException):
                        status = 0
                    if status == 200:
                        yield socket_path, worker.pid
                        return
                    time.sleep(0.1)
                raise RuntimeError("Native llama-server did not become ready")
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        worker.kill()
                        worker.wait()


def _python(runs: int, grammar: str, *, split_sample_wait: bool):
    from llama_cpp import llama_synchronize

    from src.graph.prompts import REASON_SYSTEM
    from src.inference import llm, telemetry
    from src.inference.grammar import load_grammar

    compiled = load_grammar(grammar)
    if compiled is None:
        raise RuntimeError("The Python action grammar failed to compile")
    model = llm._get_llm()
    threads = (model.n_threads, model.n_threads_batch)
    sample = model.sample
    completion = model.create_completion
    request_params = {}
    sample_ms = 0.0
    wait_ms = 0.0

    def timed_sample(*args, **kwargs):
        nonlocal sample_ms, wait_ms
        started = time.perf_counter()
        if split_sample_wait:
            llama_synchronize(model._ctx.ctx)
            synced = time.perf_counter()
            wait_ms += (synced - started) * 1000
            started = synced
        result = sample(*args, **kwargs)
        sample_ms += (time.perf_counter() - started) * 1000
        return result

    def capture_prompt(**kwargs):
        ids = kwargs["prompt"]
        if not isinstance(ids, list) or not ids or not all(type(token) is int and token >= 0 for token in ids):
            raise RuntimeError("Expected token IDs from the Python chat formatter")
        if kwargs.get("grammar") is not compiled:
            raise RuntimeError("The Python call did not use the action grammar")
        request_params.update(
            prompt=ids,
            stop=kwargs.get("stop") or [],
            grammar=grammar,
            cache_prompt=True,
            n_predict=kwargs["max_tokens"],
            temperature=kwargs["temperature"],
            repeat_penalty=kwargs["repeat_penalty"],
            presence_penalty=kwargs["presence_penalty"],
            frequency_penalty=kwargs["frequency_penalty"],
        )
        return completion(**kwargs)

    requests = {}
    rows = {name: [] for name, _, _ in base._SCENARIOS}
    decisions: dict[str, list[dict]] = {name: [] for name in rows}
    try:
        with patch.object(model, "sample", timed_sample), patch.object(model, "create_completion", capture_prompt):
            for _ in range(runs + 1):
                for name, prompt, verify in base._SCENARIOS:
                    request_params.clear()
                    sample_ms = 0.0
                    wait_ms = 0.0
                    with telemetry.run(name) as trace:
                        started = time.perf_counter()
                        raw = llm.call_llm(
                            REASON_SYSTEM,
                            prompt,
                            num_predict=base._NUM_PREDICT,
                            temperature=base._TEMPERATURE,
                            grammar=compiled,
                        )
                        elapsed = (time.perf_counter() - started) * 1000
                    if not request_params or requests.setdefault(name, request_params.copy()) != request_params:
                        raise RuntimeError("Python prompt tokens or generation settings changed between runs")
                    decision = llm.extract_json(raw)
                    (call,) = trace.llm_calls
                    rows[name].append(
                        {
                            "call_ms": elapsed,
                            "sample_ms": sample_ms,
                            "verified": bool(verify(decision)),
                            "sample_sync_ms": wait_ms if split_sample_wait else None,
                            **{key: getattr(call, key) for key in base._METRICS[1:]},
                        }
                    )
                    decisions[name].append(decision)
        peak = lifetime_max_phys_footprint()
    finally:
        model.close()
        llm._llm_instance = None
    return rows, decisions, requests, threads, peak


def _native(runs: int, socket_path: str, requests: dict, decisions: dict) -> dict:
    from src.inference.llm import extract_json

    rows = {name: [] for name, _, _ in base._SCENARIOS}
    for index in range(runs + 1):
        for name, _, verify in base._SCENARIOS:
            started = time.perf_counter()
            status, data = _request(socket_path, "/completion", requests[name])
            elapsed = (time.perf_counter() - started) * 1000
            if status != 200:
                raise RuntimeError(f"Native completion failed (HTTP {status})")
            decision = extract_json(data["content"])
            timings = data["timings"]
            if data["tokens_evaluated"] != len(requests[name]["prompt"]):
                raise RuntimeError("Native completion did not report the same number of prompt tokens")
            rows[name].append(
                {
                    "call_ms": elapsed,
                    "sample_ms": None,
                    "verified": bool(verify(decision)),
                    "same_decision": decision == decisions[name][index],
                    "prompt_tokens": data["tokens_evaluated"],
                    "evaluated_prompt_tokens": timings["prompt_n"],
                    "completion_tokens": data["tokens_predicted"],
                    "reused_tokens": timings.get("cache_n"),
                    "prefill_ms": timings["prompt_ms"],
                    "decode_ms": timings["predicted_ms"],
                }
            )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=base._ROOT / "models" / "gemma-4-E2B-it-Q4_K_M.gguf")
    parser.add_argument("--runs", type=int, default=30, help="Measured interleaved rounds (after one warm-up)")
    parser.add_argument(
        "--split-sample-wait",
        action="store_true",
        help="Diagnostic run: synchronize before each Python sample to measure device wait separately",
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    model = args.model.resolve()
    if args.runs < 1 or not model.is_relative_to(base._ROOT):
        parser.error("Use at least one repeat and a verified GGUF within the workspace")
    binary = shutil.which("llama-server")
    if not binary:
        parser.error("llama-server must already be installed")
    server_version = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=5, check=True)

    # Do not load the app's saved model selection or .env; pin equivalent benchmark settings.
    os.environ.update(
        LOKI_IGNORE_SAVED_MODEL="1",
        LOKI_LLM_BACKEND="llamacpp",
        LOKI_OFFLINE_STRICT="1",
        LOKI_MODEL_PATH=str(model),
        LOKI_INFER_MODE="inprocess",
        LOKI_MEMORY_PROFILE="standard",
        LOKI_N_BATCH="512",
        LOKI_N_CTX="4096",
        LOKI_N_GPU_LAYERS="-1",
        LOKI_KV_TYPE="8",
        LOKI_CHAT_FORMAT="auto",
        LOKI_MLOCK="1",
        LOKI_PROMPT_CACHE_MB="0",
        LOKI_SPECULATIVE_MODE="none",
        LOKI_LORA_PATH="",
        LOKI_DRAFT_MODEL_PATH="",
        LOKI_MMPROJ_PATH="",
    )
    from src.runtime_policy import configure_offline_environment

    configure_offline_environment()
    from src.graph.grammars import ACTION_GRAMMAR
    from src.inference import telemetry
    from src.inference.local_artifacts import require_verified_gguf

    verified = require_verified_gguf(str(model), "LOKI_MODEL_PATH")
    print("Benchmarking the Python binding", flush=True)
    python, decisions, requests, threads, python_peak = _python(
        args.runs,
        ACTION_GRAMMAR,
        split_sample_wait=args.split_sample_wait,
    )
    print("Benchmarking native llama-server", flush=True)
    with _server(binary, verified, threads) as (socket_path, pid):
        native = _native(args.runs, socket_path, requests, decisions)
        native_peak = lifetime_max_phys_footprint(pid)

    cases = {}
    passed = True
    for name, _, _ in base._SCENARIOS:
        rows = {"python": python[name], "native": native[name]}
        stats = {arm: base._summary(samples[1:]) for arm, samples in rows.items()}
        python_sample = telemetry.summarize([row["sample_ms"] for row in python[name][1:]])
        python_wait = (
            telemetry.summarize([row["sample_sync_ms"] for row in python[name][1:]]) if args.split_sample_wait else None
        )
        matches = sum(row["same_decision"] for row in native[name][1:])
        speedup = stats["python"]["call_ms"]["p50"] / stats["native"]["call_ms"]["p50"]
        passed &= all(row["verified"] for samples in rows.values() for row in samples)
        print(
            f"{name}: Python/native p50 {stats['python']['call_ms']['p50']:.1f}/"
            f"{stats['native']['call_ms']['p50']:.1f} ms ({speedup:.2f}x); {matches}/{args.runs} decisions match"
        )
        cases[name] = {
            "summary": stats,
            "python_sample_ms": dict(zip(("p50", "p95"), python_sample)),
            "python_sample_sync_ms": dict(zip(("p50", "p95"), python_wait)) if python_wait else None,
            "native_p50_speedup": speedup,
            "matching_decisions": matches,
            "rows_first_is_warmup": rows,
        }
    report = {
        "commit": base._command_output("git", "rev-parse", "HEAD"),
        "model": model.name,
        "passed": passed,
        "llama_cpp_python": base._version("llama-cpp-python"),
        "llama_server": (server_version.stdout + server_version.stderr).strip(),
        "threads": dict(zip(("decode", "batch"), threads)),
        "split_sample_wait": args.split_sample_wait,
        "peak_phys_footprint_bytes": {"python_runner": python_peak, "native_worker": native_peak},
        "cases": cases,
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
