"""The voice time limit and the stored transcript must fit together (DECISIONS D-044)."""

from __future__ import annotations

from app.core import security
from app.core.config import Settings
from app.services.voice_agent import MAX_TRANSCRIPT_CHARS, SEGMENT_SECONDS, TRANSCRIPT_PURPOSE

DB_LIMIT = 8000  # voice_turns.transcript_enc CHECK (char_length <= 8000), migration 0005


def test_the_longest_transcript_still_fits_the_column_once_sealed():
    longest = "ধ" * MAX_TRANSCRIPT_CHARS  # Bangla: 3 UTF-8 bytes per character, the worst case
    sealed = security.encrypt("k" * 48, TRANSCRIPT_PURPOSE, longest)
    assert len(sealed) <= DB_LIMIT


def test_pieces_stay_inside_the_speech_services_30_second_limit():
    assert SEGMENT_SECONDS < 30  # Sarvam REST: at most 30 s per call
    s = Settings(_env_file=None)
    assert s.voice_max_seconds == 120
    assert -(-s.voice_max_seconds // SEGMENT_SECONDS) == 5  # pieces per question
