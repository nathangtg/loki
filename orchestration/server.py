from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path


def _watch_parent(parent_fd: int) -> None:
    with os.fdopen(parent_fd, "rb") as parent:
        parent.read(1)
    os.kill(os.getpid(), signal.SIGTERM)
    # Bound cleanup time even if a native dependency is stuck.
    threading.Event().wait(5)
    os._exit(1)


def _terminate(_signum: int, _frame: object) -> None:
    raise SystemExit(0)


def main() -> int:
    parser = argparse.ArgumentParser(description="Loki orchestration server")
    parser.add_argument("--port", type=int, default=9820)
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    inherited_token = os.environ.pop("LOKI_API_TOKEN", None)
    handshake = None
    if args.managed:
        if not inherited_token:
            parser.error("Managed startup requires an inherited API credential.")
        os.umask(0o077)
        os.environ["LOKI_MANAGED"] = "1"
        signal.signal(signal.SIGTERM, _terminate)
        # Keep startup logs (including native library output) off the control pipe.
        handshake = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="ascii")
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        parent_fd = os.dup(sys.stdin.fileno())
        with open(os.devnull, "rb") as devnull:
            os.dup2(devnull.fileno(), sys.stdin.fileno())
        threading.Thread(target=_watch_parent, args=(parent_fd,), daemon=True, name="loki-parent").start()
    else:
        os.environ.pop("LOKI_MANAGED", None)

    from dotenv import load_dotenv

    from src.paths import DATA_DIR, STATE_DIR

    if STATE_DIR is not None:
        DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        load_dotenv(STATE_DIR / ".env", override=False)
        os.environ.setdefault("HF_HOME", str(STATE_DIR / "cache" / "huggingface"))
        os.environ.setdefault("MOONSHINE_VOICE_CACHE", str(STATE_DIR / "cache" / "moonshine"))
    else:
        project = Path(__file__).resolve().parent
        env_file = project.parent / ".env"
        load_dotenv(env_file if env_file.exists() else project / ".env", override=False)
    os.environ.pop("LOKI_API_TOKEN", None)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

    from src.runtime_policy import configure_offline_environment

    configure_offline_environment()

    from src.inference.config import log_memory_profile
    from src.inference.llm import get_active_llm_state
    from src.server.config import LOGGER
    from src.server.handler import LokiHTTPServer
    from src.server.job_store import start_job_sweeper
    from src.server.local_auth import LocalAuthError, load_local_api_token
    from src.server.warmup import warmup

    try:
        api_token = load_local_api_token(inherited_token)
    except LocalAuthError as exc:
        LOGGER.error("%s", exc)
        return 1

    server = LokiHTTPServer(0 if args.managed else args.port, api_token)
    if handshake is not None:
        with handshake:
            print(server.server_port, file=handshake)
    LOGGER.info("Loki orchestration server running on http://127.0.0.1:%d", server.server_port)
    active_llm = get_active_llm_state()
    LOGGER.info("LLM backend: %s | model: %s", active_llm["backend"], active_llm["display_name"])
    log_memory_profile()
    LOGGER.info("POST /assist  — run pipeline")
    LOGGER.info("GET  /health  — health check")
    LOGGER.info("POST /voice/session                  — start a voice session")
    LOGGER.info("POST /voice/session/<id>/audio        — push PCM audio (?seq=&final=)")
    LOGGER.info("GET  /voice/session/<id>/events       — poll session events (?after=)")
    LOGGER.info("GET  /voice/session/<id>/audio        — pull synthesized PCM (?after=&limit=)")
    LOGGER.info("POST /voice/session/<id>/reply        — answer a pending question")
    LOGGER.info("POST /voice/session/<id>/cancel       — cancel a session")

    threading.Thread(target=warmup, daemon=True, name="loki-warmup").start()
    start_job_sweeper()

    with server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        logging.getLogger("loki.server").info("Shutting down.")
