from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import requests

from src.runtime_policy import reject_network_in_offline

LOGGER = logging.getLogger(__name__)

_REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_REVISION_PATTERN = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_BYTES = 256 * 1024

# Pinned default GGUF curated option matching local_artifacts.py and Makefile.
CURATED_HF_MODELS: tuple[dict[str, Any], ...] = (
    {
        "id": "gemma-4-e2b-it-q4km",
        "display_name": "Gemma 4 E2B Instruct (Q4_K_M)",
        "repo_id": "unsloth/gemma-4-E2B-it-GGUF",
        "revision": "0314792d7f1f7e229411f620751375812bb9faf2",
        "filename": "gemma-4-E2B-it-Q4_K_M.gguf",
        "size_bytes": 3_106_738_272,
        "sha256": "740185b21d22ceb83a11c3aa62ad5842ef32c70f6096d756bbee85a1e4ec34b8",
        "mmproj_filename": "mmproj-BF16.gguf",
        "mmproj_size_bytes": 986_833_728,
        "mmproj_sha256": "a402f10fb5780bf91d03a10cd89061139f522bee2e679b1291bbfdcd71d9547d",
        "gated": False,
        "note": "Recommended for 8 GB+ Macs. Pinned SHA-256 verified.",
    },
)


class HFDownloadError(RuntimeError):
    """Raised when a Hugging Face repo inspection or download fails."""


class HFGatedRepoError(HFDownloadError):
    """Raised when Hugging Face requires license acceptance and authentication."""

    def __init__(self, repo_id: str, message: Optional[str] = None) -> None:
        self.repo_id = repo_id
        self.terms_url = f"https://huggingface.co/{repo_id}"
        super().__init__(
            message
            or (
                f"{repo_id} requires accepting its license on Hugging Face and signing in. "
                f"Accept terms at {self.terms_url}, then run `make login` (or set HF_TOKEN)."
            )
        )


class HFDownloadCancelled(HFDownloadError):
    """Raised when the user cancels an in-flight download."""


def valid_hf_repo_id(repo_id: str) -> bool:
    if not isinstance(repo_id, str):
        return False
    cleaned = repo_id.strip()
    if not cleaned or ".." in cleaned:
        return False
    return bool(_REPO_PATTERN.fullmatch(cleaned))


def valid_hf_filename(filename: str) -> bool:
    if not isinstance(filename, str):
        return False
    cleaned = filename.strip()
    if not cleaned or cleaned.startswith("/") or "\\" in cleaned:
        return False
    parts = cleaned.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return cleaned.lower().endswith(".gguf")


def valid_hf_revision(revision: str) -> bool:
    if not isinstance(revision, str):
        return False
    cleaned = revision.strip()
    if not cleaned or ".." in cleaned or cleaned.startswith("/"):
        return False
    return bool(_REVISION_PATTERN.fullmatch(cleaned))


def get_hf_token() -> Optional[str]:
    """Reads an existing Hugging Face token without touching the network."""
    env_token = os.getenv("HF_TOKEN") or os.getenv("HUGGING_FACE_HUB_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()
    try:
        from huggingface_hub import get_token

        tok = get_token()
        return tok.strip() if isinstance(tok, str) and tok.strip() else None
    except Exception:
        return None


def has_hf_token() -> bool:
    return get_hf_token() is not None


def _file_sha256(path: Path, cancel_event: Optional[threading.Event] = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise HFDownloadCancelled("Download cancelled by user.")
            chunk = stream.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _weight_sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
    name_low = item["filename"].lower()
    preferred = 0 if "q4_k_m" in name_low else (1 if "q4_k" in name_low else 2)
    return (preferred, item.get("size_bytes") or 0, name_low)


def inspect_repo(repo_id: str, *, revision: str = "main") -> dict[str, Any]:
    """Lists .gguf weight and mmproj files in a Hugging Face repo (blocked in strict offline)."""
    reject_network_in_offline()
    cleaned_repo = repo_id.strip()
    cleaned_rev = (revision or "main").strip()
    if not valid_hf_repo_id(cleaned_repo):
        raise HFDownloadError("Enter a valid Hugging Face repo ID (owner/model-name).")
    if not valid_hf_revision(cleaned_rev):
        raise HFDownloadError("Invalid Hugging Face revision.")

    token = get_hf_token()
    terms_url = f"https://huggingface.co/{cleaned_repo}"
    try:
        from huggingface_hub import HfApi
        from huggingface_hub.errors import GatedRepoError, HfHubHTTPError, RepositoryNotFoundError

        api = HfApi(token=token)
        info = api.model_info(repo_id=cleaned_repo, revision=cleaned_rev, files_metadata=True)
    except GatedRepoError:
        return {
            "status": "ok",
            "repo_id": cleaned_repo,
            "revision": cleaned_rev,
            "gated": True,
            "auth_required": True,
            "terms_url": terms_url,
            "token_present": token is not None,
            "weights": [],
            "projectors": [],
            "error": (
                f"{cleaned_repo} is gated. Accept its terms on Hugging Face and run `make login` "
                "(or set HF_TOKEN), then retry."
            ),
        }
    except RepositoryNotFoundError as exc:
        raise HFDownloadError(f"Repository not found on Hugging Face: {cleaned_repo}") from exc
    except HfHubHTTPError as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if code in (401, 403):
            raise HFGatedRepoError(cleaned_repo) from exc
        raise HFDownloadError(f"Hugging Face API error for {cleaned_repo}: {exc}") from exc
    except Exception as exc:
        raise HFDownloadError(f"Could not inspect {cleaned_repo}: {exc}") from exc

    weights: list[dict[str, Any]] = []
    projectors: list[dict[str, Any]] = []
    for sib in getattr(info, "siblings", None) or []:
        rfilename = str(getattr(sib, "rfilename", "") or "")
        if not valid_hf_filename(rfilename):
            continue
        lfs = getattr(sib, "lfs", None)
        lfs_sha = ""
        lfs_size = 0
        if isinstance(lfs, dict):
            lfs_sha = str(lfs.get("sha256") or "")
            lfs_size = int(lfs.get("size") or 0)
        elif lfs is not None:
            lfs_sha = str(getattr(lfs, "sha256", "") or "")
            lfs_size = int(getattr(lfs, "size", 0) or 0)
        size_bytes = int(getattr(sib, "size", 0) or lfs_size or 0)
        entry = {
            "filename": rfilename,
            "size_bytes": size_bytes,
            "sha256": lfs_sha if _SHA256_PATTERN.fullmatch(lfs_sha) else "",
        }
        if "mmproj" in Path(rfilename).name.lower():
            projectors.append(entry)
        else:
            weights.append(entry)

    weights.sort(key=_weight_sort_key)
    projectors.sort(key=lambda item: (item["size_bytes"], item["filename"].lower()))

    return {
        "status": "ok",
        "repo_id": cleaned_repo,
        "revision": str(getattr(info, "sha", "") or cleaned_rev),
        "gated": bool(getattr(info, "gated", False)),
        "auth_required": False,
        "terms_url": terms_url,
        "token_present": token is not None,
        "weights": weights,
        "projectors": projectors,
        "error": None,
    }


def _resolve_expected_sha256(repo_id: str, filename: str, revision: str, provided: Optional[str]) -> str:
    if provided and _SHA256_PATTERN.fullmatch(provided.strip().lower()):
        return provided.strip().lower()
    for item in CURATED_HF_MODELS:
        if item["repo_id"] == repo_id and item["revision"] == revision:
            if item["filename"] == filename:
                return item["sha256"]
            if item.get("mmproj_filename") == filename:
                return item.get("mmproj_sha256", "")
    # Best-effort lookup from HF LFS metadata so arbitrary repos also get SHA-256 verification.
    try:
        inspected = inspect_repo(repo_id, revision=revision)
        for group in (inspected.get("weights", []), inspected.get("projectors", [])):
            for entry in group:
                if entry["filename"] == filename and entry.get("sha256"):
                    return entry["sha256"]
    except Exception:
        pass
    return ""


def download_file(
    repo_id: str,
    filename: str,
    *,
    dest_dir: Path,
    revision: str = "main",
    expected_sha256: Optional[str] = None,
    on_progress: Optional[Callable[[dict[str, Any]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: tuple[float, float] = (10.0, 60.0),
) -> dict[str, Any]:
    """Resumably downloads a .gguf file from Hugging Face and verifies its SHA-256."""
    reject_network_in_offline()
    cleaned_repo = repo_id.strip()
    cleaned_file = filename.strip()
    cleaned_rev = (revision or "main").strip()
    if not valid_hf_repo_id(cleaned_repo):
        raise HFDownloadError("Enter a valid Hugging Face repo ID (owner/model-name).")
    if not valid_hf_filename(cleaned_file):
        raise HFDownloadError("Filename must be a valid .gguf file.")
    if not valid_hf_revision(cleaned_rev):
        raise HFDownloadError("Invalid Hugging Face revision.")

    dest_dir = dest_dir.expanduser().resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    local_name = Path(cleaned_file).name
    dest_path = dest_dir / local_name
    part_path = dest_dir / f"{local_name}.part"

    expected = _resolve_expected_sha256(cleaned_repo, cleaned_file, cleaned_rev, expected_sha256)

    # Short-circuit if already downloaded and verified.
    if dest_path.is_file():
        size_now = dest_path.stat().st_size
        if expected:
            if on_progress:
                on_progress(
                    {
                        "phase": f"Verifying existing {local_name}…",
                        "completed_bytes": size_now,
                        "total_bytes": size_now,
                    }
                )
            existing_sha = _file_sha256(dest_path, cancel_event=cancel_event)
            if existing_sha == expected:
                return {
                    "path": str(dest_path),
                    "filename": local_name,
                    "size_bytes": size_now,
                    "sha256": existing_sha,
                    "verified": True,
                }
        elif size_now > 0:
            existing_sha = _file_sha256(dest_path, cancel_event=cancel_event)
            return {
                "path": str(dest_path),
                "filename": local_name,
                "size_bytes": size_now,
                "sha256": existing_sha,
                "verified": False,
            }

    quoted_file = "/".join(urllib.parse.quote(seg, safe="") for seg in cleaned_file.split("/"))
    url = f"https://huggingface.co/{cleaned_repo}/resolve/{urllib.parse.quote(cleaned_rev, safe='/')}/{quoted_file}"

    headers = {"User-Agent": "LOKI/0.2 (macOS local assistant)"}
    token = get_hf_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    resume_offset = part_path.stat().st_size if part_path.is_file() else 0
    if resume_offset > 0:
        headers["Range"] = f"bytes={resume_offset}-"

    try:
        with requests.get(url, headers=headers, stream=True, timeout=timeout, allow_redirects=True) as resp:
            if resp.status_code in (401, 403):
                raise HFGatedRepoError(cleaned_repo)
            if resp.status_code == 416 and resume_offset > 0:
                # Existing .part already covers or exceeds remote length; restart cleanly.
                part_path.unlink(missing_ok=True)
                resume_offset = 0
                headers.pop("Range", None)
                return download_file(
                    cleaned_repo,
                    cleaned_file,
                    dest_dir=dest_dir,
                    revision=cleaned_rev,
                    expected_sha256=expected,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                    timeout=timeout,
                )
            if resp.status_code == 404:
                raise HFDownloadError(f"File '{cleaned_file}' was not found in {cleaned_repo}.")
            if resp.status_code not in (200, 206):
                raise HFDownloadError(f"Hugging Face returned HTTP {resp.status_code} for {cleaned_file}.")

            if resp.status_code == 200 and resume_offset > 0:
                # Server ignored Range; overwrite from byte 0.
                resume_offset = 0

            # Capture LFS SHA-256 from response header if we didn't have one yet.
            if not expected:
                linked = str(resp.headers.get("X-Linked-Etag") or resp.headers.get("ETag") or "").strip('"')
                if _SHA256_PATTERN.fullmatch(linked.lower()):
                    expected = linked.lower()

            content_len = int(resp.headers.get("Content-Length") or 0)
            total_bytes = (resume_offset + content_len) if content_len > 0 else 0
            completed = resume_offset
            mode = "ab" if resume_offset > 0 and resp.status_code == 206 else "wb"
            last_report = 0.0

            if on_progress:
                on_progress(
                    {
                        "phase": f"Resuming {local_name}…" if resume_offset > 0 else f"Downloading {local_name}…",
                        "completed_bytes": completed,
                        "total_bytes": total_bytes,
                    }
                )

            with part_path.open(mode) as out:
                for chunk in resp.iter_content(chunk_size=_CHUNK_BYTES):
                    if cancel_event is not None and cancel_event.is_set():
                        raise HFDownloadCancelled("Download cancelled by user.")
                    if not chunk:
                        continue
                    out.write(chunk)
                    completed += len(chunk)
                    now = time.monotonic()
                    if on_progress and (now - last_report >= 0.15 or (total_bytes and completed >= total_bytes)):
                        last_report = now
                        on_progress(
                            {
                                "phase": f"Downloading {local_name}…",
                                "completed_bytes": completed,
                                "total_bytes": total_bytes,
                            }
                        )
    except (HFDownloadCancelled, HFGatedRepoError, HFDownloadError):
        raise
    except requests.RequestException as exc:
        if cancel_event is not None and cancel_event.is_set():
            raise HFDownloadCancelled("Download cancelled by user.") from exc
        raise HFDownloadError(f"Download failed for {cleaned_file}: {exc}") from exc

    if on_progress:
        on_progress(
            {
                "phase": f"Verifying SHA-256 for {local_name}…",
                "completed_bytes": completed,
                "total_bytes": total_bytes or completed,
            }
        )

    actual_sha = _file_sha256(part_path, cancel_event=cancel_event)
    if expected and actual_sha != expected:
        part_path.unlink(missing_ok=True)
        raise HFDownloadError(
            f"SHA-256 mismatch for {local_name} (expected {expected[:12]}…, got {actual_sha[:12]}…). "
            "Corrupt partial file was removed."
        )

    os.replace(part_path, dest_path)
    return {
        "path": str(dest_path),
        "filename": local_name,
        "size_bytes": dest_path.stat().st_size,
        "sha256": actual_sha,
        "verified": bool(expected),
    }
