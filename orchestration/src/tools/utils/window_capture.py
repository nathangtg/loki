from __future__ import annotations

import logging
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import mac_bridge

logger = logging.getLogger(__name__)


@dataclass
class CaptureResult:

    path: Path
    window_x: int
    window_y: int
    window_w: int
    window_h: int
    is_logical: bool
    scale_factor: float


def _get_frontmost_window_info() -> dict[str, Any] | None:
    if platform.system() != "Darwin":
        return None
    try:
        import Quartz
        import AppKit as _AppKit

        NSWorkspace = getattr(_AppKit, 'NSWorkspace')

        active = NSWorkspace.sharedWorkspace().activeApplication()
        if active is None:
            return None
        pid = int(active.get("NSApplicationProcessIdentifier", 0))
        if pid == 0:
            return None

        opts = (
            Quartz.kCGWindowListOptionOnScreenOnly
            | Quartz.kCGWindowListExcludeDesktopElements
        )
        windows = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID)
        if not windows:
            return None

        for w in windows:
            if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer", 99) == 0:
                bounds = w.get("kCGWindowBounds", {})
                return {
                    "window_id": int(w["kCGWindowNumber"]),
                    "pid": pid,
                    "x": float(bounds.get("X", 0)),
                    "y": float(bounds.get("Y", 0)),
                    "width": float(bounds.get("Width", 0)),
                    "height": float(bounds.get("Height", 0)),
                    "owner": w.get("kCGWindowOwnerName", ""),
                }
    except Exception as exc:
        logger.debug("Could not get frontmost window info: %s", exc)
    return None


def downscale_to_logical(
    path: Path,
    *,
    window_w: float | None = None,
    max_edge: int = 1280,
) -> float:
    # Use the window's own logical width so mixed-DPI and non-fullscreen windows scale correctly.
    try:
        from PIL import Image

        with Image.open(path) as img:
            physical_w, physical_h = img.size

        scale = 1.0
        if window_w and window_w > 0 and physical_w > window_w * 1.1:
            scale = physical_w / float(window_w)
            target_w = max(1, round(physical_w / scale))
            target_h = max(1, round(physical_h / scale))
        else:
            target_w, target_h = physical_w, physical_h

        longest = max(target_w, target_h)
        if max_edge > 0 and longest > max_edge:
            k = max_edge / float(longest)
            target_w = max(1, round(target_w * k))
            target_h = max(1, round(target_h * k))
            scale = physical_w / float(target_w)

        if target_w == physical_w and target_h == physical_h:
            return 1.0

        with Image.open(path) as img:
            resized = img.resize((target_w, target_h), Image.LANCZOS)
            resized.save(path)

        logger.debug(
            "Downscaled %s from %dx%d → %dx%d (%.2f×)",
            path.name,
            physical_w,
            physical_h,
            target_w,
            target_h,
            scale,
        )
        return scale
    except Exception as exc:
        logger.debug("Downscale failed, keeping original: %s", exc)
        return 1.0


def redact_secure_fields(
    path: Path,
    *,
    window_x: float,
    window_y: float,
    window_w: float,
    window_h: float,
    secure_rects: list[tuple[float, float, float, float]],
    margin_px: int = 2,
) -> int:
    if not secure_rects or window_w <= 0 or window_h <= 0:
        return 0
    try:
        from PIL import Image, ImageDraw

        with Image.open(path) as img:
            img_w, img_h = img.size
            sx = img_w / float(window_w)
            sy = img_h / float(window_h)
            draw = ImageDraw.Draw(img)
            masked = 0
            for rx, ry, rw, rh in secure_rects:
                if rw <= 0 or rh <= 0:
                    continue
                x0 = max(0, int((rx - window_x) * sx) - margin_px)
                y0 = max(0, int((ry - window_y) * sy) - margin_px)
                x1 = min(img_w, int((rx + rw - window_x) * sx) + margin_px)
                y1 = min(img_h, int((ry + rh - window_y) * sy) + margin_px)
                if x1 > x0 and y1 > y0:
                    draw.rectangle([x0, y0, x1, y1], fill="black")
                    masked += 1
            if masked:
                img.save(path)
            return masked
    except Exception as exc:
        logger.debug("redact_secure_fields failed: %s", exc)
        return 0


def get_latest_frame_b64(*, max_age_s: float = 5.0) -> str:
    try:
        from src.server.screen_buffer import get_screen_buffer

        frame = get_screen_buffer().latest(max_age_s=max_age_s)
        return frame.jpeg_b64 if frame else ""
    except Exception:
        return ""


def capture_focused_window(path: Path) -> CaptureResult | None:
    ok, result = mac_bridge.try_call(
        "capture.window",
        {"output_path": str(path), "max_edge": 1280},
        timeout=10.0,
    )
    if ok and isinstance(result, dict) and path.exists():
        return CaptureResult(
            path=path,
            window_x=int(result.get("window_x", 0)),
            window_y=int(result.get("window_y", 0)),
            window_w=int(result.get("window_w", 0)),
            window_h=int(result.get("window_h", 0)),
            is_logical=bool(result.get("is_logical", False)),
            scale_factor=float(result.get("scale_factor", 1.0)),
        )

    info = _get_frontmost_window_info()
    if info is None:
        return None

    wid = info["window_id"]

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["screencapture", "-x", "-o", "-l", str(wid), str(path)],
            check=True,
            capture_output=True,
            timeout=10,
        )
    except Exception as exc:
        logger.debug("screencapture -l failed: %s", exc)
        return None

    if not path.exists():
        return None

    scale = downscale_to_logical(path, window_w=float(info["width"]))

    return CaptureResult(
        path=path,
        window_x=int(info["x"]),
        window_y=int(info["y"]),
        window_w=int(info["width"]),
        window_h=int(info["height"]),
        is_logical=scale > 1.0,
        scale_factor=scale,
    )
