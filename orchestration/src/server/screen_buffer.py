from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class DisplayGeometry:
    display_id: int = 0
    x: float = 0.0
    y: float = 0.0
    width_pt: float = 0.0
    height_pt: float = 0.0
    scale: float = 1.0

    def to_global(self, shot_x: float, shot_y: float, shot_w: int, shot_h: int) -> tuple[float, float]:
        w = max(1, shot_w)
        h = max(1, shot_h)
        cx = min(max(shot_x, 0.0), float(w - 1))
        cy = min(max(shot_y, 0.0), float(h - 1))
        gx = self.x + (cx + 0.5) * self.width_pt / float(w)
        gy = self.y + (cy + 0.5) * self.height_pt / float(h)
        return round(gx, 1), round(gy, 1)


@dataclass(frozen=True)
class ScreenFrame:
    seq: int
    ts: float
    received_at: float
    width: int
    height: int
    jpeg_b64: str
    display: DisplayGeometry = field(default_factory=DisplayGeometry)
    changed_rect: tuple[int, ...] = ()


class ScreenFrameBuffer:
    """Thread-safe in-memory ring buffer of redacted screen frames pushed from LokiOrb."""

    def __init__(self, capacity: int = 16) -> None:
        self._lock = threading.Lock()
        self._frames: deque[ScreenFrame] = deque(maxlen=max(1, capacity))

    def push(self, payload: dict[str, Any]) -> ScreenFrame:
        disp_raw = payload.get("display") or {}
        display = DisplayGeometry(
            display_id=int(disp_raw.get("id", 0) or 0),
            x=float(disp_raw.get("x", 0.0) or 0.0),
            y=float(disp_raw.get("y", 0.0) or 0.0),
            width_pt=float(disp_raw.get("width_pt", 0.0) or 0.0),
            height_pt=float(disp_raw.get("height_pt", 0.0) or 0.0),
            scale=float(disp_raw.get("scale", 1.0) or 1.0),
        )
        changed_raw = payload.get("changed_rect") or []
        changed = tuple(int(v) for v in changed_raw) if isinstance(changed_raw, (list, tuple)) else ()
        frame = ScreenFrame(
            seq=int(payload.get("seq", 0) or 0),
            ts=float(payload.get("ts", 0.0) or 0.0),
            received_at=time.monotonic(),
            width=int(payload.get("width", 0) or 0),
            height=int(payload.get("height", 0) or 0),
            jpeg_b64=str(payload.get("jpeg_b64") or ""),
            display=display,
            changed_rect=changed,
        )
        with self._lock:
            self._frames.append(frame)
        return frame

    def latest(self, *, max_age_s: float = 5.0) -> ScreenFrame | None:
        with self._lock:
            if not self._frames:
                return None
            frame = self._frames[-1]
        if max_age_s > 0 and (time.monotonic() - frame.received_at) > max_age_s:
            return None
        return frame

    def is_stale(
        self,
        seq: int,
        *,
        now: float | None = None,
        point: tuple[int, int] | None = None,
        radius: int = 48,
        stale_ms: float = 1500.0,
    ) -> bool:
        """Spatial stale-target check mirroring Swift FrameHistory.isStale."""
        with self._lock:
            snapshot = list(self._frames)
        base = next((f for f in snapshot if f.seq == seq), None)
        if base is None:
            return False
        cur_t = time.monotonic() if now is None else now
        if (cur_t - base.received_at) * 1000.0 <= stale_ms:
            return False
        later = [f for f in snapshot if f.seq > seq]
        if not later:
            return False
        if point is None:
            return True
        px, py = point
        for f in later:
            r = f.changed_rect
            if not r:
                continue
            if len(r) != 4:
                return True
            if (
                px + radius >= r[0]
                and px - radius <= r[0] + r[2]
                and py + radius >= r[1]
                and py - radius <= r[1] + r[3]
            ):
                return True
        return False

    def clear(self) -> None:
        with self._lock:
            self._frames.clear()


_BUFFER: ScreenFrameBuffer | None = None


def get_screen_buffer() -> ScreenFrameBuffer:
    global _BUFFER
    if _BUFFER is None:
        _BUFFER = ScreenFrameBuffer()
    return _BUFFER
