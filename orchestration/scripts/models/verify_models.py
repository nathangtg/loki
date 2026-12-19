from __future__ import annotations

import os
import sys

from src.audio.stt.artifacts import MoonshineVariant
from src.audio.stt.artifacts import verify_artifacts as verify_stt
from src.audio.stt.artifacts import verify_crc32c
from src.audio.tts.artifacts import verify_artifacts as verify_tts
from src.inference.embedding_artifacts import MODEL_PATH_ENV, resolve_model_file
from src.inference.embedding_artifacts import verify_artifact as verify_embedding


def main() -> int:
    errors = [f"tts: {e}" for e in verify_tts()]
    for variant in MoonshineVariant:
        errors += [f"stt {variant.value}: {e}" for e in verify_stt(variant) + verify_crc32c(variant)]
    # The embedding GGUF is optional (`make embeddings-gguf`); verify it once it is provisioned.
    if os.environ.get(MODEL_PATH_ENV) or resolve_model_file().exists():
        errors += [f"embeddings: {e}" for e in verify_embedding()]
    else:
        print("embeddings: GGUF not provisioned (optional, run `make embeddings-gguf`)")

    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("all model artifacts verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
