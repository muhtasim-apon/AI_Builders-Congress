"""Unit tests for WAV validation (plan.md P4)."""

from __future__ import annotations

import struct

import pytest

from app.domain.audio import AudioError, parse_wav

LIMITS = {"max_seconds": 30.0, "max_bytes": 1024 * 1024}


def wav(  # noqa: PLR0913
    seconds: float = 2.0,
    *,
    rate: int = 16_000,
    channels: int = 1,
    bits: int = 16,
    audio_format: int = 1,
    extra_chunk: bytes = b"",
    declared_data: int | None = None,
) -> bytes:
    data = b"\x00\x00" * int(seconds * rate) * channels * (bits // 16 or 1)
    fmt = struct.pack(
        "<HHIIHH", audio_format, channels, rate, rate * channels * bits // 8, channels * bits // 8,
        bits,
    )  # fmt: skip
    size = len(data) if declared_data is None else declared_data
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + extra_chunk
    body += b"data" + struct.pack("<I", size) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_valid_16k_mono_wav():
    info = parse_wav(wav(2.0), **LIMITS)
    assert (info.sample_rate, info.channels, info.bits) == (16_000, 1, 16)
    assert info.seconds == pytest.approx(2.0)


def test_unknown_chunks_are_skipped_including_odd_padding():
    odd = b"LIST" + struct.pack("<I", 3) + b"abc" + b"\x00"  # 3 bytes + pad byte
    assert parse_wav(wav(1.0, extra_chunk=odd), **LIMITS).seconds == pytest.approx(1.0)


def test_streamed_wav_with_wrong_data_size_uses_real_bytes():
    info = parse_wav(wav(1.0, declared_data=0xFFFFFFFF), **LIMITS)
    assert info.seconds == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"", "empty"),
        (b"RIFF", "not_wav"),
        (b"ID3\x04" + b"\x00" * 40, "not_wav"),  # an MP3 renamed to .wav
        (b"RIFF\x00\x00\x00\x00WEBM" + b"\x00" * 40, "not_wav"),
        (b"RIFF\x00\x00\x00\x00WAVE", "truncated"),  # no chunks at all
        (b"RIFF\x00\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00", "truncated"),  # cut inside fmt
        (b"RIFF\x00\x00\x00\x00WAVEfmt \x04\x00\x00\x00abcd", "truncated"),  # fmt too small
        (wav(1.0).replace(b"data", b"junk"), "truncated"),  # no data chunk
        (wav(1.0, audio_format=3), "not_pcm"),  # float WAV
        (wav(1.0, channels=2), "unsupported_format"),
        (wav(1.0, bits=8), "unsupported_format"),
        (wav(1.0, rate=4_000), "bad_sample_rate"),
        (wav(0.5, rate=96_000), "bad_sample_rate"),
        (wav(0.1), "too_short"),
        (wav(31.0), "too_long"),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_bad_audio_is_rejected_with_a_safe_reason(data, reason):
    with pytest.raises(AudioError) as exc:
        parse_wav(data, **{**LIMITS, "max_bytes": 10 * 1024 * 1024})
    assert exc.value.reason == reason


def test_size_limit_is_checked_before_parsing():
    with pytest.raises(AudioError) as exc:
        parse_wav(wav(10.0), max_seconds=30.0, max_bytes=1000)
    assert exc.value.reason == "too_large"


def test_non_bytes_input_is_empty():
    with pytest.raises(AudioError) as exc:
        parse_wav("RIFF", **LIMITS)  # type: ignore[arg-type]
    assert exc.value.reason == "empty"
