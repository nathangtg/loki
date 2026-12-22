from __future__ import annotations

import argparse

from src.audio.stt.provision import prepare_voice_models


def main() -> int:
    parser = argparse.ArgumentParser(description="Download and verify Moonshine STT models")
    parser.parse_args()

    failures = prepare_voice_models()
    if failures:
        raise SystemExit("verification failed:\n  " + "\n  ".join(failures))
    print("Moonshine artifacts verified (size + CRC32C)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
