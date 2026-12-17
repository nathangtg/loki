from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image

import src.server.handler as handler_mod
from src.server.screen_buffer import DisplayGeometry, ScreenFrameBuffer
from src.tools.utils.window_capture import downscale_to_logical, redact_secure_fields


def test_display_geometry_to_global_handles_secondary_negative_origin():
    disp = DisplayGeometry(display_id=2, x=-1920.0, y=0.0, width_pt=1920.0, height_pt=1080.0, scale=2.0)
    gx, gy = disp.to_global(640.0, 360.0, shot_w=1280, shot_h=720)
    assert abs(gx - (-959.2)) < 1.0
    assert abs(gy - 540.8) < 1.0


def test_screen_buffer_push_latest_and_spatial_staleness():
    buf = ScreenFrameBuffer(capacity=4)
    f1 = buf.push(
        {
            "seq": 1,
            "ts": 10.0,
            "width": 1280,
            "height": 720,
            "changed_rect": [0, 0, 1280, 720],
            "jpeg_b64": "ZmFrZQ==",
        }
    )
    buf.push(
        {
            "seq": 2,
            "ts": 12.0,
            "width": 1280,
            "height": 720,
            "changed_rect": [100, 100, 50, 50],
            "jpeg_b64": "ZmFrZTI=",
        }
    )
    assert buf.latest() is not None
    assert buf.latest().seq == 2

    # Not stale if under stale_ms
    assert buf.is_stale(1, now=f1.received_at + 0.5, point=(120, 120)) is False
    # Stale if past stale_ms AND later frame changed near point
    assert buf.is_stale(1, now=f1.received_at + 2.0, point=(120, 120)) is True
    # Not stale if later frame only changed far away from target point
    assert buf.is_stale(1, now=f1.received_at + 2.0, point=(900, 600)) is False


def test_post_screen_frame_endpoint(monkeypatch):
    buf = ScreenFrameBuffer()
    monkeypatch.setattr(handler_mod, "get_screen_buffer", lambda: buf)

    payload = json.dumps(
        {
            "seq": 7,
            "ts": 42.5,
            "width": 1280,
            "height": 800,
            "changed_rect": [10, 20, 30, 40],
            "display": {"id": 1, "x": 0, "y": 0, "width_pt": 1440, "height_pt": 900, "scale": 2.0},
            "jpeg_b64": "aGVsbG8=",
        }
    ).encode()

    responses: list[tuple[int, dict]] = []
    h = object.__new__(handler_mod.LokiHandler)
    h.headers = {"Content-Length": str(len(payload))}  # type: ignore[assignment]
    h.rfile = io.BytesIO(payload)  # type: ignore[assignment]
    h._respond = lambda code, body: responses.append((code, body))  # type: ignore[method-assign]
    h._handle_screen_frame()

    assert responses == [(200, {"status": "ok", "seq": 7})]
    latest = buf.latest()
    assert latest is not None and latest.jpeg_b64 == "aGVsbG8="


def test_downscale_to_logical_uses_window_width_and_max_edge(tmp_path: Path):
    p = tmp_path / "win.png"
    Image.new("RGB", (2000, 1000), color="white").save(p)

    scale = downscale_to_logical(p, window_w=1000.0, max_edge=1280)
    assert scale == 2.0
    with Image.open(p) as img:
        assert img.size == (1000, 500)


def test_redact_secure_fields_blacks_out_password_region(tmp_path: Path):
    p = tmp_path / "pw.png"
    Image.new("RGB", (400, 200), color="white").save(p)

    masked = redact_secure_fields(
        p,
        window_x=100.0,
        window_y=50.0,
        window_w=400.0,
        window_h=200.0,
        secure_rects=[(150.0, 100.0, 100.0, 30.0)],
    )
    assert masked == 1
    with Image.open(p) as img:
        # Center of masked rect (x=100, y=65 in window-local pixels) must be black
        assert img.getpixel((100, 65)) == (0, 0, 0)
        # Outside the rect must remain white
        assert img.getpixel((10, 10)) == (255, 255, 255)
