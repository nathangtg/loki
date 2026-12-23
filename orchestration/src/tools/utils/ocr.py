from __future__ import annotations

import logging
import platform
import sys
import time
from pathlib import Path
from typing import Any

from . import mac_bridge
from .constants import SCREENSHOTS_DIR, VALID_IMAGE_EXTENSIONS
from src.graph.llm import call_llm_vision

LOGGER = logging.getLogger(__name__)
_VISION_NS: dict[str, Any] | None = None


def latest_screenshot() -> Path | None:
    if not SCREENSHOTS_DIR.exists():
        return None
    candidates = [
        p
        for p in SCREENSHOTS_DIR.iterdir()
        if p.suffix.lower() in VALID_IMAGE_EXTENSIONS
    ]
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def get_scale_factor(img_path: Path) -> float:
    if platform.system() != "Darwin":
        return 1.0
    ok, result = mac_bridge.try_call(
        "display.scale",
        {"image_path": str(img_path)},
        timeout=2.0,
    )
    if ok and isinstance(result, dict) and result.get("scale_factor") is not None:
        return float(result["scale_factor"])
    try:
        import pyautogui
        from PIL import Image

        logical_w, _ = pyautogui.size()
        with Image.open(img_path) as img:
            physical_w, _ = img.size
        return 2.0 if physical_w > logical_w * 1.5 else 1.0
    except Exception:
        return 2.0


def _load_apple_vision() -> dict[str, Any] | None:
    global _VISION_NS
    if _VISION_NS is not None:
        return _VISION_NS
    if sys.platform != "darwin":
        return None
    try:
        import objc

        ns: dict[str, Any] = {}
        objc.loadBundle("Vision", ns, bundle_path="/System/Library/Frameworks/Vision.framework")
        objc.registerMetaDataForSelector(
            b"VNImageRequestHandler",
            b"performRequests:error:",
            {"arguments": {3: {"type_modifier": b"o"}}},
        )
        _VISION_NS = ns
        return _VISION_NS
    except Exception as exc:
        LOGGER.debug("ocr: Apple Vision framework unavailable: %s", exc)
        return None


def _run_apple_vision_ocr(img_path: Path) -> list[str]:
    ok, result = mac_bridge.try_call(
        "vision.ocr",
        {"image_path": str(img_path), "accurate": True},
        timeout=45.0,
    )
    if ok and isinstance(result, dict) and isinstance(result.get("lines"), list):
        lines = [str(line).strip() for line in result["lines"] if str(line).strip()]
        if lines:
            LOGGER.info(
                "ocr: LokiMacBridge Vision extracted %d text lines from %s in %.1f ms",
                len(lines),
                img_path,
                float(result.get("duration_ms", 0.0)),
            )
        return lines

    ns = _load_apple_vision()
    if ns is None:
        return []
    try:
        from Foundation import NSDictionary, NSURL

        t0 = time.perf_counter()
        request = ns["VNRecognizeTextRequest"].alloc().init()
        request.setRecognitionLevel_(0)  # 0 = accurate, 1 = fast
        request.setUsesLanguageCorrection_(True)
        url = NSURL.fileURLWithPath_(str(img_path))
        handler = ns["VNImageRequestHandler"].alloc().initWithURL_options_(url, NSDictionary.dictionary())
        if handler is None:
            return []
        ok, err = handler.performRequests_error_([request], None)
        if not ok:
            LOGGER.debug("ocr: Apple Vision performRequests failed: %s", err)
            return []
        lines: list[str] = []
        for obs in request.results() or []:
            candidates = obs.topCandidates_(1)
            if candidates:
                text = str(candidates[0].string()).strip()
                if text:
                    lines.append(text)
        if lines:
            LOGGER.info(
                "ocr: Apple Vision extracted %d text lines from %s in %.1f ms",
                len(lines),
                img_path,
                (time.perf_counter() - t0) * 1000.0,
            )
        return lines
    except Exception as exc:
        LOGGER.debug("ocr: Apple Vision OCR failed: %s", exc)
        return []


def run_ocr(img_path: Path) -> list[str]:
    vision_lines = _run_apple_vision_ocr(img_path)
    if vision_lines:
        return vision_lines

    try:
        raw = call_llm_vision(
            img_path=str(img_path),
            prompt=(
                "List every piece of visible text on this screen, one per line. "
                "Include menu items, buttons, labels, headings, body text, and "
                "status bar text. Output ONLY the text, no descriptions or "
                "commentary. Do not number the lines."
            ),
            system="You are a precise screen reader. Extract all visible text.",
            num_predict=2048,
            temperature=0.0,
        )
        lines = [line.strip() for line in raw.splitlines() if line.strip()]
        LOGGER.info("ocr: vision extracted %d text lines from %s", len(lines), img_path)
        return lines
    except Exception as exc:
        LOGGER.warning("ocr: vision-based OCR failed: %s", exc)
        return []
