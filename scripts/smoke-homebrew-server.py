from __future__ import annotations

import json
import os
import secrets
import select
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path


def main() -> None:
    server = Path(sys.argv[1]).resolve()
    home = Path(sys.argv[2]).resolve()
    token = secrets.token_hex(32)
    env = {
        "HOME": str(home),
        "PATH": os.defpath,
        "LOKI_API_TOKEN": token,
        "LOKI_LLM_BACKEND": "llamacpp",
        "LOKI_OFFLINE_STRICT": "1",
    }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with subprocess.Popen(
        [sys.executable, "-B", "-s", str(server), "--managed"],
        cwd=home,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as child:
        try:
            if not select.select([child.stdout], [], [], 45)[0]:
                raise RuntimeError("Packaged backend did not announce its port.")
            port = int(child.stdout.readline())
            if not 0 < port < 65536:
                raise RuntimeError("Packaged backend announced an invalid port.")
            url = f"http://127.0.0.1:{port}/ready"
            headers = {"Authorization": f"Bearer {token}"}
            try:
                response = opener.open(urllib.request.Request(url, headers=headers), timeout=5)
            except urllib.error.HTTPError as exc:
                if exc.code != 503:
                    raise
                response = exc
            with response:
                if json.load(response)["profile"] != "strict_offline":
                    raise RuntimeError("Packaged backend did not report readiness in offline mode.")
            child.stdin.close()
            if child.wait(timeout=8) != 0:
                raise RuntimeError("Packaged backend did not stop cleanly.")
        finally:
            if child.poll() is None:
                child.kill()


if __name__ == "__main__":
    main()
