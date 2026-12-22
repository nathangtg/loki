from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from src.paths import WEIGHTS_DIR

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = PROJECT_ROOT / "model-manifests" / "embeddinggemma-300m-gguf.json"
DEFAULT_MODEL_DIR = WEIGHTS_DIR / "embeddings"
MODEL_PATH_ENV = "LOKI_EMBED_GGUF_PATH"
_REVISION_PATTERN = re.compile(r"[0-9a-f]{40}")
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class EmbeddingArtifactContract:
    model_id: str
    revision: str
    filename: str
    size_bytes: int
    sha256: str


def load_artifact_contract(manifest_path: Path = MANIFEST_PATH) -> EmbeddingArtifactContract:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError("Unsupported embedding artifact manifest schema")
    model, item = data["model"], data["file"]
    contract = EmbeddingArtifactContract(
        model_id=model["id"],
        revision=model["revision"],
        filename=item["path"],
        size_bytes=item["size_bytes"],
        sha256=item["sha256"],
    )
    path = Path(contract.filename)
    if (
        not _REVISION_PATTERN.fullmatch(contract.revision)
        or not _SHA256_PATTERN.fullmatch(contract.sha256)
        or contract.size_bytes <= 0
        or path.is_absolute()
        or len(path.parts) != 1
        or path.suffix != ".gguf"
    ):
        raise ValueError("Invalid embedding artifact manifest")
    return contract


def resolve_model_file(contract: EmbeddingArtifactContract | None = None) -> Path:
    env_path = os.environ.get(MODEL_PATH_ENV, "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_MODEL_DIR / (contract or load_artifact_contract()).filename


def verify_artifact(path: Path | None = None, contract: EmbeddingArtifactContract | None = None) -> list[str]:
    contract = contract or load_artifact_contract()
    path = path or resolve_model_file(contract)
    if not path.is_file():
        return [f"Missing file: {path}"]
    actual_size = path.stat().st_size
    if actual_size != contract.size_bytes:
        return [f"Size mismatch for {path.name}: expected {contract.size_bytes}, got {actual_size}"]
    with path.open("rb") as stream:
        actual_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual_hash != contract.sha256:
        return [f"SHA-256 mismatch for {path.name}: expected {contract.sha256}, got {actual_hash}"]
    return []
