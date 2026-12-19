from __future__ import annotations

import argparse
from pathlib import Path

from huggingface_hub import hf_hub_download

from src.inference.embedding_artifacts import (
    DEFAULT_MODEL_DIR,
    load_artifact_contract,
    verify_artifact,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Download the pinned EmbeddingGemma GGUF and verify its SHA-256")
    parser.add_argument("--destination", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    contract = load_artifact_contract()
    path = Path(
        hf_hub_download(
            repo_id=contract.model_id,
            filename=contract.filename,
            revision=contract.revision,
            local_dir=args.destination.expanduser(),
            force_download=args.force,
        )
    )
    errors = verify_artifact(path, contract)
    if errors:
        parser.error("; ".join(errors))
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
