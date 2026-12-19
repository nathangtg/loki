from __future__ import annotations

import argparse
import os
import threading
from pathlib import Path

from dotenv import load_dotenv

_inherited_api_token = os.environ.get("LOKI_API_TOKEN")
_env_file = Path(__file__).resolve().parent.parent / ".env"
if not _env_file.exists():
    _env_file = Path(__file__).resolve().parent / ".env"
load_dotenv(_env_file, override=False)
os.environ.pop("LOKI_API_TOKEN", None)

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from src.runtime_policy import configure_offline_environment

configure_offline_environment()

from src.graph.config import LLM_BACKEND, MODEL_PATH, MLX_MODEL_PATH
from src.inference.config import log_memory_profile
from src.server.config import LOGGER
from src.server.handler import LokiHTTPServer
from src.server.job_store import start_job_sweeper
from src.server.local_auth import LocalAuthError, load_local_api_token
from src.server.warmup import warmup


def main() -> int:
    parser = argparse.ArgumentParser(description="Loki orchestration server")
    parser.add_argument("--port", type=int, default=9820)
    args = parser.parse_args()

    try:
        api_token = load_local_api_token(_inherited_api_token)
    except LocalAuthError as exc:
        LOGGER.error("%s", exc)
        return 1

    server = LokiHTTPServer(args.port, api_token)
    LOGGER.info("Loki orchestration server running on http://127.0.0.1:%d", server.server_port)
    LOGGER.info("LLM backend: %s | model: %s", LLM_BACKEND, MLX_MODEL_PATH if LLM_BACKEND == "mlx" else MODEL_PATH or "(LOKI_MODEL_PATH not set)")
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
        LOGGER.info("Shutting down.")
