from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from src.inference import apple_fm, hf_gguf, ollama
from src.inference.config import SUPPORTED_LLM_BACKENDS, save_model_selection
from src.inference.llm import LLMBusyError, configure_active_llm, get_active_llm_state
from src.inference.local_artifacts import require_verified_gguf
from src.paths import MODELS_DIR, STATE_DIR
from src.runtime_memory import is_constrained, memory_profile
from src.runtime_policy import OfflinePolicyError, reject_network_in_offline, strict_offline
from src.server.readiness import set_component

LOGGER = logging.getLogger("loki.server.models")

_PULL_TTL_SECONDS = 1800

_pulls_lock = threading.Lock()
_pulls: dict[str, dict[str, Any]] = {}
_pull_cancel_events: dict[str, threading.Event] = {}

_hf_lock = threading.Lock()
_hf_downloads: dict[str, dict[str, Any]] = {}
_hf_cancel_events: dict[str, threading.Event] = {}


def default_models_dir() -> Path:
    override = os.getenv("LOKI_MODELS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return MODELS_DIR


class ModelValidationError(ValueError):
    """Raised when a model selection or pull request contains invalid input."""


def _model_search_dirs(extra_path: str = "") -> list[Path]:
    candidates = [
        default_models_dir(),
        MODELS_DIR,
    ]
    if STATE_DIR is None:
        candidates.append(Path.home() / ".loki" / "models")
    if extra_path:
        p = Path(extra_path).expanduser()
        parent = p.parent if p.suffix else p
        if parent not in candidates:
            candidates.append(parent)
    seen: set[Path] = set()
    existing: list[Path] = []
    for directory in candidates:
        try:
            resolved = directory.resolve()
        except OSError:
            continue
        if resolved not in seen and resolved.is_dir():
            seen.add(resolved)
            existing.append(resolved)
    return existing


def discover_local_models(extra_path: str = "") -> list[dict[str, Any]]:
    """Finds local .gguf weights and mmproj files in standard LOKI model directories."""
    found: list[dict[str, Any]] = []
    seen_files: set[Path] = set()
    for directory in _model_search_dirs(extra_path):
        try:
            entries = sorted(directory.glob("*.gguf"))
        except OSError:
            continue
        for entry in entries:
            try:
                resolved = entry.resolve(strict=True)
                if not resolved.is_file() or resolved in seen_files:
                    continue
                size_bytes = resolved.stat().st_size
            except OSError:
                continue
            seen_files.add(resolved)
            found.append(
                {
                    "name": resolved.name,
                    "path": str(resolved),
                    "size_bytes": size_bytes,
                    "is_mmproj": "mmproj" in resolved.name.lower(),
                }
            )
    found.sort(key=lambda item: (item["is_mmproj"], item["name"].lower()))
    return found


def get_models_inventory(ollama_host: Optional[str] = None) -> dict[str, Any]:
    """Returns active LLM configuration, local Ollama models, and discovered GGUF files."""
    active = get_active_llm_state()
    host = (ollama_host or active["ollama_host"]).strip() or ollama.DEFAULT_OLLAMA_HOST
    probe = ollama.probe_ollama(host)
    ollama_models: list[dict[str, Any]] = []
    error = probe["error"]
    if probe["running"]:
        try:
            ollama_models = ollama.list_models(probe["host"])
        except ollama.OllamaError as exc:
            error = str(exc)

    return {
        "status": "ok",
        "strict_offline": strict_offline(),
        "memory_profile": memory_profile(),
        "hf_token_present": hf_gguf.has_hf_token(),
        "curated_hf_models": [dict(item) for item in hf_gguf.CURATED_HF_MODELS],
        "apple_fm": apple_fm.probe_apple_fm(),
        "active": active,
        "ollama": {
            "running": probe["running"],
            "host": probe["host"],
            "version": probe["version"],
            "error": error,
            "models": ollama_models,
        },
        "local_files": discover_local_models(active.get("model_path", "")),
    }


def _validate_gguf_file(raw_path: str, label: str, env_setting: str) -> str:
    cleaned = raw_path.strip()
    if not cleaned:
        raise ModelValidationError(f"{label} is required.")
    expanded = Path(cleaned).expanduser()
    if not expanded.is_file():
        raise ModelValidationError(f"{label} not found: {cleaned}")
    if expanded.suffix.lower() != ".gguf":
        raise ModelValidationError(f"{label} must be a .gguf file.")
    resolved = str(expanded.resolve())
    if strict_offline():
        resolved = require_verified_gguf(resolved, env_setting)
    return resolved


def select_model(payload: dict[str, Any]) -> dict[str, Any]:
    """Validates, switches, and persists the active LLM backend and model."""
    backend = str(payload.get("backend") or "").strip().lower()
    if backend not in SUPPORTED_LLM_BACKENDS:
        raise ModelValidationError("Backend must be 'apple_fm', 'ollama', 'llamacpp', or 'mlx'.")

    if backend == "apple_fm":
        if strict_offline():
            raise OfflinePolicyError("Strict offline mode requires a verified local llama.cpp GGUF model.")
        probe = apple_fm.probe_apple_fm()
        if not probe["available"]:
            raise apple_fm.AppleFMError(probe.get("reason") or "Apple Foundation Model is unavailable on this Mac.")
        state = configure_active_llm(backend="apple_fm")
        save_model_selection(
            {
                "backend": state["backend"],
                "model_path": state["model_path"],
                "mmproj_path": state["mmproj_path"],
                "mlx_model_path": state["mlx_model_path"],
                "ollama_model": state["ollama_model"],
                "ollama_host": state["ollama_host"],
            }
        )
        set_component("text", ready=True)
        return {"status": "ok", "active": state}

    if backend == "ollama":
        if strict_offline():
            raise OfflinePolicyError("Strict offline mode requires a verified local llama.cpp GGUF model.")
        model_tag = str(payload.get("ollama_model") or "").strip()
        if not ollama.valid_ollama_tag(model_tag):
            raise ModelValidationError("Enter a valid Ollama model tag (for example, gemma3:4b).")
        raw_host = str(payload.get("ollama_host") or "").strip() or None
        host = ollama.normalize_ollama_host(raw_host or get_active_llm_state()["ollama_host"])

        probe = ollama.probe_ollama(host)
        if not probe["running"]:
            raise ollama.OllamaError(probe["error"] or "Ollama is not running on this Mac.")
        installed = ollama.list_models(host)
        installed_names = {item["name"] for item in installed}
        # Ollama treats bare names (e.g. "llama3.2") as ":latest".
        candidates = {model_tag, f"{model_tag}:latest"} if ":" not in model_tag else {model_tag}
        matched = next((name for name in candidates if name in installed_names), None)
        if matched is None:
            raise ModelValidationError(
                f"Ollama model '{model_tag}' is not downloaded yet. Pull it first, then select it."
            )

        state = configure_active_llm(backend="ollama", ollama_model=matched, ollama_host=host)
        save_model_selection(
            {
                "backend": state["backend"],
                "model_path": state["model_path"],
                "mmproj_path": state["mmproj_path"],
                "mlx_model_path": state["mlx_model_path"],
                "ollama_model": state["ollama_model"],
                "ollama_host": state["ollama_host"],
            }
        )
        set_component("text", ready=True)
        return {"status": "ok", "active": state}

    if backend == "llamacpp":
        resolved_model = _validate_gguf_file(
            str(payload.get("model_path") or ""), "Model file", "LOKI_MODEL_PATH"
        )
        raw_mmproj = str(payload.get("mmproj_path") or "").strip()
        resolved_mmproj = (
            _validate_gguf_file(raw_mmproj, "Vision projector (mmproj)", "LOKI_MMPROJ_PATH")
            if raw_mmproj
            else ""
        )
        state = configure_active_llm(
            backend="llamacpp",
            model_path=resolved_model,
            mmproj_path=resolved_mmproj,
        )
        save_model_selection(
            {
                "backend": state["backend"],
                "model_path": state["model_path"],
                "mmproj_path": state["mmproj_path"],
                "mlx_model_path": state["mlx_model_path"],
                "ollama_model": state["ollama_model"],
                "ollama_host": state["ollama_host"],
            }
        )
        set_component("text", ready=True)
        return {"status": "ok", "active": state}

    # backend == "mlx"
    if strict_offline():
        raise OfflinePolicyError("Strict offline mode requires a verified local llama.cpp GGUF model.")
    mlx_path = str(payload.get("mlx_model_path") or payload.get("model_path") or "").strip()
    if not mlx_path:
        raise ModelValidationError("Enter a local MLX model directory path or Hugging Face model ID.")
    if mlx_path.startswith(("/", "~", ".")):
        expanded = Path(mlx_path).expanduser()
        if not expanded.exists():
            raise ModelValidationError(f"MLX model path not found: {mlx_path}")
        mlx_path = str(expanded.resolve())
    state = configure_active_llm(backend="mlx", mlx_model_path=mlx_path)
    save_model_selection(
        {
            "backend": state["backend"],
            "model_path": state["model_path"],
            "mmproj_path": state["mmproj_path"],
            "mlx_model_path": state["mlx_model_path"],
            "ollama_model": state["ollama_model"],
            "ollama_host": state["ollama_host"],
        }
    )
    set_component("text", ready=True)
    return {"status": "ok", "active": state}


def _prune_old_pulls() -> None:
    deadline = time.monotonic() - _PULL_TTL_SECONDS
    for pull_id in list(_pulls.keys()):
        job = _pulls[pull_id]
        if job.get("done") and job.get("_updated_at", 0.0) < deadline:
            _pulls.pop(pull_id, None)
            _pull_cancel_events.pop(pull_id, None)


def _public_pull_view(job: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in job.items() if not k.startswith("_")}


def start_ollama_pull(
    tag: str,
    *,
    host: Optional[str] = None,
    auto_select: bool = True,
) -> dict[str, Any]:
    """Starts an async Ollama model pull job and returns its initial status snapshot."""
    reject_network_in_offline()
    cleaned = tag.strip()
    if not ollama.valid_ollama_tag(cleaned):
        raise ModelValidationError("Enter a valid Ollama model tag (for example, gemma3:4b).")
    normalized_host = ollama.normalize_ollama_host(host or get_active_llm_state()["ollama_host"])

    probe = ollama.probe_ollama(normalized_host)
    if not probe["running"]:
        raise ollama.OllamaError(probe["error"] or "Ollama is not running on this Mac.")

    with _pulls_lock:
        _prune_old_pulls()
        for existing in _pulls.values():
            if not existing["done"] and existing["tag"] == cleaned and existing["host"] == normalized_host:
                return _public_pull_view(existing)

        pull_id = uuid.uuid4().hex
        cancel_ev = threading.Event()
        job: dict[str, Any] = {
            "pull_id": pull_id,
            "tag": cleaned,
            "host": normalized_host,
            "status": "pulling",
            "phase": "Connecting to local Ollama…",
            "digest": "",
            "completed_bytes": 0,
            "total_bytes": 0,
            "percent": None,
            "done": False,
            "cancelled": False,
            "auto_select": bool(auto_select),
            "selected": False,
            "error": None,
            "_updated_at": time.monotonic(),
        }
        _pulls[pull_id] = job
        _pull_cancel_events[pull_id] = cancel_ev

    def _run() -> None:
        def on_progress(update: dict[str, Any]) -> None:
            completed = int(update.get("completed") or 0)
            total = int(update.get("total") or 0)
            percent = round(min(100.0, (completed / total) * 100.0), 1) if total > 0 else None
            with _pulls_lock:
                entry = _pulls.get(pull_id)
                if entry is None:
                    return
                entry["phase"] = update.get("status") or entry["phase"]
                entry["digest"] = update.get("digest") or entry["digest"]
                if total > 0:
                    entry["completed_bytes"] = completed
                    entry["total_bytes"] = total
                    entry["percent"] = percent
                entry["_updated_at"] = time.monotonic()

        try:
            ollama.pull_model(
                cleaned,
                host=normalized_host,
                on_progress=on_progress,
                cancel_event=cancel_ev,
            )
            selected = False
            select_error: Optional[str] = None
            if auto_select:
                try:
                    select_model({"backend": "ollama", "ollama_model": cleaned, "ollama_host": normalized_host})
                    selected = True
                except (ModelValidationError, ollama.OllamaError, LLMBusyError, OfflinePolicyError) as exc:
                    select_error = str(exc)
            with _pulls_lock:
                entry = _pulls.get(pull_id)
                if entry is not None:
                    entry["status"] = "completed"
                    entry["phase"] = "Ready"
                    entry["percent"] = 100.0
                    entry["done"] = True
                    entry["selected"] = selected
                    entry["error"] = select_error
                    entry["_updated_at"] = time.monotonic()
        except ollama.OllamaPullCancelled:
            with _pulls_lock:
                entry = _pulls.get(pull_id)
                if entry is not None:
                    entry["status"] = "cancelled"
                    entry["phase"] = "Cancelled"
                    entry["done"] = True
                    entry["cancelled"] = True
                    entry["_updated_at"] = time.monotonic()
        except Exception as exc:
            LOGGER.warning("Ollama pull failed for %s: %s", cleaned, exc)
            with _pulls_lock:
                entry = _pulls.get(pull_id)
                if entry is not None:
                    entry["status"] = "error"
                    entry["phase"] = "Failed"
                    entry["done"] = True
                    entry["error"] = str(exc)
                    entry["_updated_at"] = time.monotonic()

    threading.Thread(target=_run, daemon=True, name=f"loki-ollama-pull-{pull_id[:8]}").start()
    return _public_pull_view(job)


def get_ollama_pull(pull_id: str) -> Optional[dict[str, Any]]:
    with _pulls_lock:
        job = _pulls.get(pull_id)
        return _public_pull_view(job) if job is not None else None


def cancel_ollama_pull(pull_id: str) -> Optional[dict[str, Any]]:
    with _pulls_lock:
        job = _pulls.get(pull_id)
        if job is None:
            return None
        ev = _pull_cancel_events.get(pull_id)
        if ev is not None:
            ev.set()
        if not job["done"]:
            job["phase"] = "Cancelling…"
            job["cancelled"] = True
            job["_updated_at"] = time.monotonic()
        return _public_pull_view(job)


def inspect_hf_repo(repo_id: str, *, revision: str = "main") -> dict[str, Any]:
    """Inspects a Hugging Face repo for downloadable .gguf weight and mmproj files."""
    reject_network_in_offline()
    if not hf_gguf.valid_hf_repo_id(repo_id):
        raise ModelValidationError("Enter a valid Hugging Face repo ID (for example, unsloth/gemma-4-E2B-it-GGUF).")
    return hf_gguf.inspect_repo(repo_id.strip(), revision=(revision or "main").strip())


def _prune_old_hf_downloads() -> None:
    deadline = time.monotonic() - _PULL_TTL_SECONDS
    for dl_id in list(_hf_downloads.keys()):
        job = _hf_downloads[dl_id]
        if job.get("done") and job.get("_updated_at", 0.0) < deadline:
            _hf_downloads.pop(dl_id, None)
            _hf_cancel_events.pop(dl_id, None)


def start_hf_download(
    repo_id: str,
    filename: str,
    *,
    revision: str = "main",
    mmproj_filename: str = "",
    expected_sha256: str = "",
    mmproj_sha256: str = "",
    auto_select: bool = True,
) -> dict[str, Any]:
    """Starts an async resumable Hugging Face GGUF download job."""
    reject_network_in_offline()
    cleaned_repo = repo_id.strip()
    cleaned_file = filename.strip()
    cleaned_rev = (revision or "main").strip()
    cleaned_mmproj = "" if is_constrained() else mmproj_filename.strip()

    if not hf_gguf.valid_hf_repo_id(cleaned_repo):
        raise ModelValidationError("Enter a valid Hugging Face repo ID (owner/model-name).")
    if not hf_gguf.valid_hf_filename(cleaned_file):
        raise ModelValidationError("Select a valid .gguf file to download.")
    if not hf_gguf.valid_hf_revision(cleaned_rev):
        raise ModelValidationError("Invalid Hugging Face revision.")
    if cleaned_mmproj and not hf_gguf.valid_hf_filename(cleaned_mmproj):
        raise ModelValidationError("Vision projector must be a valid .gguf file.")

    dest_dir = default_models_dir()

    with _hf_lock:
        _prune_old_hf_downloads()
        for existing in _hf_downloads.values():
            if not existing["done"] and existing["repo_id"] == cleaned_repo and existing["filename"] == cleaned_file:
                return _public_pull_view(existing)

        download_id = uuid.uuid4().hex
        cancel_ev = threading.Event()
        job: dict[str, Any] = {
            "download_id": download_id,
            "repo_id": cleaned_repo,
            "revision": cleaned_rev,
            "filename": cleaned_file,
            "mmproj_filename": cleaned_mmproj,
            "status": "downloading",
            "phase": f"Connecting to Hugging Face ({cleaned_repo})…",
            "completed_bytes": 0,
            "total_bytes": 0,
            "percent": None,
            "verified_sha256": False,
            "saved_path": "",
            "saved_mmproj_path": "",
            "done": False,
            "cancelled": False,
            "auto_select": bool(auto_select),
            "selected": False,
            "gated": False,
            "terms_url": f"https://huggingface.co/{cleaned_repo}",
            "error": None,
            "_updated_at": time.monotonic(),
        }
        _hf_downloads[download_id] = job
        _hf_cancel_events[download_id] = cancel_ev

    def _update(phase: str, completed: int, total: int) -> None:
        pct = round(min(100.0, (completed / total) * 100.0), 1) if total > 0 else None
        with _hf_lock:
            entry = _hf_downloads.get(download_id)
            if entry is None:
                return
            entry["phase"] = phase
            entry["completed_bytes"] = completed
            entry["total_bytes"] = total
            entry["percent"] = pct
            entry["_updated_at"] = time.monotonic()

    def _run() -> None:
        try:
            weight_res = hf_gguf.download_file(
                cleaned_repo,
                cleaned_file,
                dest_dir=dest_dir,
                revision=cleaned_rev,
                expected_sha256=expected_sha256 or None,
                on_progress=lambda u: _update(
                    u["phase"], int(u.get("completed_bytes") or 0), int(u.get("total_bytes") or 0)
                ),
                cancel_event=cancel_ev,
            )
            saved_mmproj = ""
            verified_all = bool(weight_res.get("verified"))
            if cleaned_mmproj:
                mm_res = hf_gguf.download_file(
                    cleaned_repo,
                    cleaned_mmproj,
                    dest_dir=dest_dir,
                    revision=cleaned_rev,
                    expected_sha256=mmproj_sha256 or None,
                    on_progress=lambda u: _update(
                        u["phase"], int(u.get("completed_bytes") or 0), int(u.get("total_bytes") or 0)
                    ),
                    cancel_event=cancel_ev,
                )
                saved_mmproj = mm_res["path"]
                verified_all = verified_all and bool(mm_res.get("verified"))

            selected = False
            select_error: Optional[str] = None
            if auto_select:
                try:
                    select_model(
                        {
                            "backend": "llamacpp",
                            "model_path": weight_res["path"],
                            "mmproj_path": saved_mmproj,
                        }
                    )
                    selected = True
                except (ModelValidationError, LLMBusyError, OfflinePolicyError) as exc:
                    select_error = str(exc)

            with _hf_lock:
                entry = _hf_downloads.get(download_id)
                if entry is not None:
                    entry["status"] = "completed"
                    entry["phase"] = "Verified & ready" if verified_all else "Ready"
                    entry["percent"] = 100.0
                    entry["verified_sha256"] = verified_all
                    entry["saved_path"] = weight_res["path"]
                    entry["saved_mmproj_path"] = saved_mmproj
                    entry["done"] = True
                    entry["selected"] = selected
                    entry["error"] = select_error
                    entry["_updated_at"] = time.monotonic()
        except hf_gguf.HFDownloadCancelled:
            with _hf_lock:
                entry = _hf_downloads.get(download_id)
                if entry is not None:
                    entry["status"] = "cancelled"
                    entry["phase"] = "Cancelled (partial file kept for resume)"
                    entry["done"] = True
                    entry["cancelled"] = True
                    entry["_updated_at"] = time.monotonic()
        except hf_gguf.HFGatedRepoError as exc:
            with _hf_lock:
                entry = _hf_downloads.get(download_id)
                if entry is not None:
                    entry["status"] = "error"
                    entry["phase"] = "License acceptance required"
                    entry["done"] = True
                    entry["gated"] = True
                    entry["terms_url"] = exc.terms_url
                    entry["error"] = str(exc)
                    entry["_updated_at"] = time.monotonic()
        except Exception as exc:
            LOGGER.warning("HF GGUF download failed for %s/%s: %s", cleaned_repo, cleaned_file, exc)
            with _hf_lock:
                entry = _hf_downloads.get(download_id)
                if entry is not None:
                    entry["status"] = "error"
                    entry["phase"] = "Failed"
                    entry["done"] = True
                    entry["error"] = str(exc)
                    entry["_updated_at"] = time.monotonic()

    threading.Thread(target=_run, daemon=True, name=f"loki-hf-dl-{download_id[:8]}").start()
    return _public_pull_view(job)


def get_hf_download(download_id: str) -> Optional[dict[str, Any]]:
    with _hf_lock:
        job = _hf_downloads.get(download_id)
        return _public_pull_view(job) if job is not None else None


def cancel_hf_download(download_id: str) -> Optional[dict[str, Any]]:
    with _hf_lock:
        job = _hf_downloads.get(download_id)
        if job is None:
            return None
        ev = _hf_cancel_events.get(download_id)
        if ev is not None:
            ev.set()
        if not job["done"]:
            job["phase"] = "Cancelling…"
            job["cancelled"] = True
            job["_updated_at"] = time.monotonic()
        return _public_pull_view(job)
