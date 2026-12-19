from __future__ import annotations

import hashlib
import threading
from unittest.mock import MagicMock

import pytest

from src.inference import hf_gguf
from src.runtime_policy import OfflinePolicyError


def test_hf_validators():
    assert hf_gguf.valid_hf_repo_id("unsloth/gemma-4-E2B-it-GGUF")
    assert hf_gguf.valid_hf_repo_id("ggml-org/embeddinggemma-300M-GGUF")
    for bad in ("", "no-slash", "a/b/c", "../etc", "owner/repo with space"):
        assert not hf_gguf.valid_hf_repo_id(bad)

    assert hf_gguf.valid_hf_filename("gemma-4-E2B-it-Q4_K_M.gguf")
    assert hf_gguf.valid_hf_filename("sub/model.gguf")
    for bad in ("", "/abs/model.gguf", "../escape.gguf", "weights.safetensors"):
        assert not hf_gguf.valid_hf_filename(bad)


def test_strict_offline_blocks_inspect_and_download(monkeypatch, tmp_path):
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", True)
    with pytest.raises(OfflinePolicyError):
        hf_gguf.inspect_repo("unsloth/gemma-4-E2B-it-GGUF")
    with pytest.raises(OfflinePolicyError):
        hf_gguf.download_file("unsloth/gemma-4-E2B-it-GGUF", "model.gguf", dest_dir=tmp_path)


def test_download_file_streams_verifies_sha256_and_resumes(monkeypatch, tmp_path):
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    payload = b"GGUF" + b"0123456789abcdef" * 8
    digest = hashlib.sha256(payload).hexdigest()

    # Pre-seed first 10 bytes in .part to verify Range resume!
    part = tmp_path / "demo.gguf.part"
    part.write_bytes(payload[:10])

    captured_headers = {}

    def fake_get(url, headers=None, stream=True, timeout=None, allow_redirects=True):
        captured_headers.update(headers or {})
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.status_code = 206
        resp.headers = {"Content-Length": str(len(payload) - 10), "X-Linked-Etag": f'"{digest}"'}
        resp.iter_content.return_value = iter([payload[10:40], payload[40:]])
        return resp

    monkeypatch.setattr(hf_gguf.requests, "get", fake_get)

    progress_events = []
    res = hf_gguf.download_file(
        "unsloth/demo-GGUF",
        "demo.gguf",
        dest_dir=tmp_path,
        expected_sha256=digest,
        on_progress=progress_events.append,
    )
    assert captured_headers.get("Range") == "bytes=10-"
    assert res["verified"] is True
    assert res["sha256"] == digest
    assert (tmp_path / "demo.gguf").read_bytes() == payload
    assert not part.exists()
    assert progress_events


def test_download_file_rejects_bad_sha256_and_cleans_part(monkeypatch, tmp_path):
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)
    payload = b"GGUFcorrupt"

    def fake_get(*args, **kwargs):
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.status_code = 200
        resp.headers = {"Content-Length": str(len(payload))}
        resp.iter_content.return_value = iter([payload])
        return resp

    monkeypatch.setattr(hf_gguf.requests, "get", fake_get)

    with pytest.raises(hf_gguf.HFDownloadError, match="SHA-256 mismatch"):
        hf_gguf.download_file(
            "unsloth/demo-GGUF",
            "bad.gguf",
            dest_dir=tmp_path,
            expected_sha256="0" * 64,
        )
    assert not (tmp_path / "bad.gguf").exists()
    assert not (tmp_path / "bad.gguf.part").exists()


def test_download_file_handles_gated_403_and_cancel(monkeypatch, tmp_path):
    monkeypatch.setattr("src.runtime_policy._STRICT_OFFLINE", False)

    def gated_get(*args, **kwargs):
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.status_code = 403
        resp.headers = {}
        return resp

    monkeypatch.setattr(hf_gguf.requests, "get", gated_get)
    with pytest.raises(hf_gguf.HFGatedRepoError) as exc_info:
        hf_gguf.download_file("google/gated-GGUF", "m.gguf", dest_dir=tmp_path)
    assert exc_info.value.terms_url == "https://huggingface.co/google/gated-GGUF"

    # Cancellation leaves .part intact for resume
    cancel_ev = threading.Event()
    cancel_ev.set()

    def chunk_get(*args, **kwargs):
        resp = MagicMock()
        resp.__enter__.return_value = resp
        resp.status_code = 200
        resp.headers = {"Content-Length": "100"}
        resp.iter_content.return_value = iter([b"abcd"])
        return resp

    monkeypatch.setattr(hf_gguf.requests, "get", chunk_get)
    with pytest.raises(hf_gguf.HFDownloadCancelled):
        hf_gguf.download_file(
            "unsloth/demo-GGUF",
            "cancel.gguf",
            dest_dir=tmp_path,
            expected_sha256="0" * 64,
            cancel_event=cancel_ev,
        )
    assert not (tmp_path / "cancel.gguf").exists()
