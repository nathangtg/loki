from __future__ import annotations

import io
import struct
import wave

from src.voice.wav_utils import read_wav_as_16k_mono_f32, write_pcm16_wav_bytes


def _wav_bytes(samples: list[int], sample_width: int = 2, channels: int = 1, frame_rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(sample_width)
        wav.setframerate(frame_rate)
        if sample_width == 2:
            raw = struct.pack(f"<{len(samples)}h", *samples)
        elif sample_width == 1:
            raw = struct.pack(f"<{len(samples)}B", *samples)
        else:
            raw = struct.pack(f"<{len(samples)}i", *samples)
        wav.writeframes(raw)
    return buf.getvalue()


def test_read_16bit_mono_roundtrip():
    src = [0.0, 0.5, -0.5, 1.0, -1.0]
    out = read_wav_as_16k_mono_f32(write_pcm16_wav_bytes(src, 16_000))
    assert len(out) == len(src)
    for a, b in zip(src, out):
        assert abs(a - b) < 0.01


def test_read_stereo_averages_channels():
    raw = _wav_bytes([1000, 2000, -1000, -2000], sample_width=2, channels=2)
    out = read_wav_as_16k_mono_f32(raw)
    assert len(out) == 2
    assert abs(out[0] - 1500 / 32768.0) < 1e-6
    assert abs(out[1] - (-1500 / 32768.0)) < 1e-6


def test_read_8bit_and_32bit_samples():
    out8 = read_wav_as_16k_mono_f32(_wav_bytes([128, 0, 255], sample_width=1))
    assert len(out8) == 3
    assert abs(out8[0]) < 1e-6
    assert abs(out8[1] - (-1.0)) < 1e-6
    assert abs(out8[2] - 127 / 128.0) < 1e-6

    out32 = read_wav_as_16k_mono_f32(_wav_bytes([0, 1073741824, -1073741824], sample_width=4))
    assert len(out32) == 3
    assert abs(out32[0]) < 1e-6
    assert abs(out32[1] - 0.5) < 1e-6
    assert abs(out32[2] + 0.5) < 1e-6