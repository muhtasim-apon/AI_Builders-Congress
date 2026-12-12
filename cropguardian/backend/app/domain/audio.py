"""WAV validation for voice questions (plan.md P4). Pure logic: bytes in, facts or an error out.

The phone converts its recording to 16 kHz mono 16-bit PCM WAV before upload (Meta accepts only
WAV/MP3, DECISIONS D-043). The server checks the header itself instead of trusting the declared MIME
type, so a renamed file, a different codec or an over-long recording never reaches speech-to-text.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MIN_RATE = 8_000
MAX_RATE = 48_000
MIN_SECONDS = 0.3
_PCM = 1
_HEADER = 12
_CHUNK = 8
_FMT_MIN = 16


class AudioError(ValueError):
    """`reason` is a short code safe to store and show (never the file content)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class WavInfo:
    sample_rate: int
    channels: int
    bits: int
    data_bytes: int

    @property
    def seconds(self) -> float:
        return self.data_bytes / (self.sample_rate * self.channels * self.bits // 8)


def parse_wav(data: bytes, *, max_seconds: float, max_bytes: int) -> WavInfo:
    """Accept only mono 16-bit PCM WAV between MIN_SECONDS and `max_seconds`. Raises AudioError."""
    if not isinstance(data, bytes | bytearray) or not data:
        raise AudioError("empty")
    if len(data) > max_bytes:
        raise AudioError("too_large")
    if len(data) < _HEADER or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise AudioError("not_wav")
    (audio_format, channels, rate, bits), data_bytes = _chunks(data)
    if audio_format != _PCM:
        raise AudioError("not_pcm")
    if channels != 1 or bits != 16:
        raise AudioError("unsupported_format")
    if not MIN_RATE <= rate <= MAX_RATE:
        raise AudioError("bad_sample_rate")
    info = WavInfo(sample_rate=rate, channels=channels, bits=bits, data_bytes=data_bytes)
    if info.seconds < MIN_SECONDS:
        raise AudioError("too_short")
    if info.seconds > max_seconds:
        raise AudioError("too_long")
    return info


def _chunks(data: bytes) -> tuple[tuple[int, int, int, int], int]:
    """Walk the RIFF chunks: (format, channels, rate, bits) of `fmt ` and the real `data` length."""
    fmt: tuple[int, int, int, int] | None = None
    data_bytes: int | None = None
    pos = _HEADER
    while pos + _CHUNK <= len(data):
        chunk_id = data[pos : pos + 4]
        (size,) = struct.unpack_from("<I", data, pos + 4)
        body = pos + _CHUNK
        if chunk_id == b"fmt ":
            if size < _FMT_MIN or body + _FMT_MIN > len(data):
                raise AudioError("truncated")
            audio_format, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", data, body)
            fmt = (audio_format, channels, rate, bits)
        elif chunk_id == b"data":
            data_bytes = min(size, len(data) - body)  # a streamed WAV may under-report; trust bytes
            break
        pos = body + size + (size & 1)  # chunks are word-aligned
    if fmt is None or data_bytes is None:
        raise AudioError("truncated")
    return fmt, data_bytes
