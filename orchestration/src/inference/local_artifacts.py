from __future__ import annotations

import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path

from src.runtime_policy import OfflinePolicyError

# Hugging Face LFS SHA-256 for unsloth/gemma-4-E2B-it-GGUF at
# 0314792d7f1f7e229411f620751375812bb9faf2.
_DEFAULT_DIGESTS = {
    "gemma-4-E2B-it-Q4_K_M.gguf": "740185b21d22ceb83a11c3aa62ad5842ef32c70f6096d756bbee85a1e4ec34b8",
    "mmproj-BF16.gguf": "a402f10fb5780bf91d03a10cd89061139f522bee2e679b1291bbfdcd71d9547d",
}


@lru_cache(maxsize=4)
def _sha256(path: Path, _fingerprint: tuple[int, ...]) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require_verified_gguf(value: str, setting: str) -> str:
    expected = os.getenv(f"{setting}_SHA256") or _DEFAULT_DIGESTS.get(Path(value).name, "")
    try:
        path = Path(value).resolve(strict=True)
        if path.suffix != ".gguf" or not path.is_file():
            raise OSError
        stat = path.stat()
        fingerprint = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except (OSError, ValueError, RuntimeError):
        raise OfflinePolicyError(f"Set {setting} to an existing local GGUF prepared before going offline.") from None
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise OfflinePolicyError(f"Set {setting}_SHA256 to the trusted SHA-256 for this GGUF.")
    try:
        valid = _sha256(path, fingerprint) == expected
    except OSError:
        valid = False
    if not valid:
        raise OfflinePolicyError(f"{setting} failed SHA-256 verification. Re-provision the artifact before going offline.")
    return str(path)
