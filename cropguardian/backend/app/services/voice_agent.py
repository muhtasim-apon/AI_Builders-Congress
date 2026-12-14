"""Voice agent (phase 13, DECISIONS D-044): a bounded agent that helps a farmer by voice or text.

One turn: speech-to-text (audio only) -> encrypted transcript -> scrub personal details -> optional
photo diagnosis (the existing scan pipeline, so outbreak counting still works) -> the model's intent
(only a suggestion) -> `voice_policy.next_action` decides -> curated question, grounded advice
(validator, static-card fallback), "not sure" or a hand-over to a person.

Privacy and safety:
- audio and photo bytes are never stored. A turn runs as an in-process background task, NOT an
  arq job, because arq would store the job arguments (the audio) in Redis. Audio (at most 1 MiB
  per piece of <= 28 s, VOICE_MAX_SECONDS in all) stays in memory; a photo over 1 MiB may be
  spooled by the web framework (Starlette) to a temporary file that is deleted when the request
  ends, exactly as for scan uploads;
- the transcript is stored encrypted (AES-GCM, purpose-bound key) and only the owning farmer can
  read it (row-level security; staff cannot);
- the model only ever sees scrubbed words and never a phone number, name or the photo of the person;
- logs carry turn ids, actions and reasons only: never words, audio, photos or phone numbers.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core import security
from app.core.authz import Principal, authorize
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError
from app.core.ids import uuid7
from app.core.logging import get_logger
from app.core.tenancy import db_context_for
from app.db.session import session_scope, system_scope
from app.domain import outbreak_rules, voice_policy
from app.domain.voice_policy import Decision, IntentReply, QuestionBank, TurnState
from app.services.llm import INTENT_PROMPT_VERSION, LlamaService, LlmUnavailableError
from app.services.scans import ScanService
from app.services.stt import (
    AUDIO_TYPES,
    SttService,
    SttUnavailableError,
    SttUnclearError,
    sniff_audio,
)

log = get_logger("cg.voice")

BANK_FILE = Path(__file__).resolve().parent.parent / "data" / "clarify_questions.json"
TRANSCRIPT_PURPOSE = "voice_transcript"
MAX_TRANSCRIPT_CHARS = 1_800  # ~2 min of speech; still fits transcript_enc (8000) once sealed
# Sarvam's REST speech-to-text takes at most 30 s per call: the phone records pieces this long
# (2 s margin for recorder timing) and the server transcribes each piece, then joins the text.
SEGMENT_SECONDS = 28
MAX_TEXT_CHARS = 500
STALE_AFTER = timedelta(minutes=3)  # a turn still running after this is reported as timed out
SHUTDOWN_GRACE_S = 15.0  # below gunicorn's graceful_timeout (20 s)
MAX_PARALLEL_TURNS = 4  # protects the small free instance
LIST_LIMIT = 30
_UUID = re.compile(r"[0-9a-fA-F-]{36}")
_IDEM = re.compile(r"[A-Za-z0-9_-]{8,80}")
_OPTION = re.compile(r"[a-z0-9_.]{1,80}")
_HANDOVER_RISKS = frozenset({"health", "severe", "dose", "human"})

# Team-authored, not expert-reviewed; Bangla reviewed by Raisa (sync plan S2).
ESCALATION_TEXT: dict[str, tuple[str, str]] = {
    "not_sure_twice": (
        "আমি নিশ্চিত হতে পারছি না। একজন কৃষি কর্মকর্তাকে দেখানো ভালো।",
        "I can't be sure. It is best to show this to an agriculture officer.",
    ),
    "risk_words": (
        "আপনার কথায় ঝুঁকির লক্ষণ আছে। এখনই উপজেলা কৃষি অফিস বা কৃষি কর্মকর্তার সাথে যোগাযোগ করুন। "
        "কেউ অসুস্থ হলে দেরি না করে ডাক্তারের কাছে যান।",
        "What you describe sounds risky. Contact the Upazila Agriculture Office or an agriculture "
        "officer now. If anyone feels ill, see a doctor without delay.",
    ),
    # same reason on the wire; chosen when the words are about a person's health (poison, fainting)
    "risk_words_health": (
        "কেউ বিষ খেয়ে থাকলে বা অসুস্থ হলে এখনই কাছের হাসপাতালে যান। ফসলের বিষয়ে পরে উপজেলা কৃষি "
        "অফিসের সাথে যোগাযোগ করুন।",
        "If someone swallowed poison or feels ill, go to the nearest hospital now. Contact "
        "the Upazila Agriculture Office about the crop later.",
    ),
    "dose_question": (
        "ওষুধের নাম বা মাত্রা আমরা বলি না। উপজেলা কৃষি অফিস বা উপসহকারী কৃষি কর্মকর্তার কাছ থেকে " "জেনে নিন।",
        "We do not give medicine names or doses. Please ask the Upazila Agriculture Office or the "
        "Sub-Assistant Agriculture Officer.",
    ),
    "asks_for_human": (
        "এ বিষয়ে একজন কৃষি কর্মকর্তার সাথে কথা বলা ভালো।",
        "It is best to talk to an agriculture officer about this.",
    ),
    "not_rice": (
        "আমি শুধু ধানের রোগ নিয়ে সাহায্য করতে পারি। অন্য ফসলের জন্য উপজেলা কৃষি অফিসে যোগাযোগ করুন।",
        "I can only help with rice diseases. For other crops, contact the Upazila Agriculture "
        "Office.",
    ),
    "off_topic": (
        "আমি শুধু ধানের রোগ নিয়ে সাহায্য করতে পারি। আপনার ধানের সমস্যার কথা বলুন।",
        "I can only help with rice diseases. Please tell me about the problem with your rice.",
    ),
}
_CONVERSATION_UPDATES = {  # complete constant statements: no SQL is assembled at run time
    "ask": "UPDATE voice_conversations SET clarify_count = clarify_count + 1, "
    "asked_question_ids = array_append(asked_question_ids, CAST(:q AS text)) "
    "WHERE id = CAST(:c AS uuid)",
    "advise": "UPDATE voice_conversations SET disease = CAST(:d AS text) "
    "WHERE id = CAST(:c AS uuid)",
    "not_sure": "UPDATE voice_conversations SET not_sure_count = not_sure_count + 1 "
    "WHERE id = CAST(:c AS uuid)",
    "escalate": "UPDATE voice_conversations SET status = 'escalated' WHERE id = CAST(:c AS uuid)",
}
_FAIL_ANY = (
    "UPDATE voice_turns SET status = 'failed', error_code = :e, action = NULL, updated_at = now() "
    "WHERE id = CAST(:i AS uuid)"
)
_FAIL_RUNNING = _FAIL_ANY + " AND status IN ('queued','transcribed')"
OFFICE_GUIDANCE = (
    "আপনার উপজেলা কৃষি অফিস / উপসহকারী কৃষি কর্মকর্তার কাছে যান।",
    "Go to your Upazila Agriculture Office / Sub-Assistant Agriculture Officer.",
)


def _seed(turn_id: str) -> int:
    """Turn ids are UUIDv7 with random low bits; a retried turn reuses its id, so it gets the
    same question and wording."""
    return uuid.UUID(turn_id).int & 0xFFFF_FFFF


def load_bank(diseases: frozenset[str], path: Path = BANK_FILE) -> QuestionBank:
    return voice_policy.parse_bank(json.loads(path.read_text(encoding="utf-8")), diseases)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


@dataclass
class TurnJob:
    """Everything one background turn needs. Audio and photo bytes live only here, in memory."""

    turn_id: str
    conversation_id: str
    principal: Principal
    kind: str  # audio | text | answer
    region_code: str
    request_id: str
    text: str = ""
    answer_option_id: str | None = None
    audio_parts: list[tuple[bytes, str]] = field(default_factory=list, repr=False)
    image: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class Evidence:
    disease: str | None = None
    band: str | None = None
    view: dict[str, Any] | None = None  # the scan as the farmer would see it


class VoiceAgent:
    def __init__(
        self,
        settings: Settings,
        engine: AsyncEngine,
        llm: LlamaService,
        stt: SttService,
        scans: ScanService,
        bank: QuestionBank | None = None,
    ) -> None:
        self.s = settings
        self.engine = engine
        self.llm = llm
        self.stt = stt
        self.scans = scans
        self.diseases = scans.kb.disease_codes
        self.bank = bank or load_bank(self.diseases)
        self._slots = asyncio.Semaphore(MAX_PARALLEL_TURNS)
        self._pending: set[asyncio.Task[None]] = set()
        self._running: dict[asyncio.Task[None], str] = {}  # task -> turn id

    # --- gates ----------------------------------------------------------------------------------
    def _enabled(self, p: Principal | None) -> Principal:
        authorize(p, "voice:use")  # 401 without a session, 403 for staff
        if p is None or self.s.voice_mode == "off":
            raise AppError(404, "not_found")
        return p

    def ensure_enabled(self, p: Principal | None) -> Principal:
        """For the router: checked before any upload is read."""
        return self._enabled(p)

    @property
    def max_segments(self) -> int:
        """Pieces one question may have: ceil(VOICE_MAX_SECONDS / SEGMENT_SECONDS)."""
        return -(-self.s.voice_max_seconds // SEGMENT_SECONDS)

    @staticmethod
    def audio_type(data: bytes) -> str:
        """The recording's real type from its first bytes; the browser's label is not trusted."""
        kind = sniff_audio(data)
        if kind is None:
            raise AppError(415, "audio_type")
        return kind

    async def turn_exists(self, p: Principal, key: str) -> bool:
        return bool(_IDEM.fullmatch(key or "")) and await self._turn_by_key(p, key) is not None

    def status(self, p: Principal | None, consent_granted: bool) -> dict[str, Any]:
        authorize(p, "voice:use")
        return {
            "mode": self.s.voice_mode,
            "stt": self.s.stt_provider,
            "max_seconds": self.s.voice_max_seconds,
            "segment_seconds": SEGMENT_SECONDS,
            "max_audio_bytes": self.s.voice_max_audio_bytes,
            "audio_types": list(AUDIO_TYPES) if self.stt.accepts_audio else [],
            "consent_granted": consent_granted,
            "retention_days": self.s.voice_retention_days,
        }

    async def consent_granted(self, p: Principal) -> bool:
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            row = (
                await db.execute(
                    text(
                        "SELECT granted FROM consents WHERE user_id = CAST(:u AS uuid) "
                        "AND purpose = 'voice_processing' ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"u": p.user_id},
                )
            ).first()
        return bool(row and row[0])

    # --- conversations --------------------------------------------------------------------------
    async def create_conversation(
        self, p: Principal | None, *, region_code: str, scan_id: str | None
    ) -> dict[str, Any]:
        p = self._enabled(p)
        if region_code not in outbreak_rules.DIVISIONS:
            raise AppError(422, "region_invalid")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        now = utcnow()
        async with session_scope(self.engine, ctx) as db:
            if scan_id is not None:
                if not _UUID.fullmatch(scan_id):
                    raise AppError(404, "not_found")
                own = await db.execute(
                    text(
                        "SELECT 1 FROM scans WHERE id = CAST(:s AS uuid) "
                        "AND user_id = CAST(:u AS uuid)"
                    ),
                    {"s": scan_id, "u": p.user_id},
                )
                if own.first() is None:  # RLS hides other farmers' scans: same as missing
                    raise AppError(404, "not_found")
            row = (
                (
                    await db.execute(
                        text(
                            "INSERT INTO voice_conversations (id, tenant_id, user_id, scan_id, "
                            "region_code, synthetic, created_at, expires_at) VALUES "
                            "(CAST(:id AS uuid), :t, CAST(:u AS uuid), CAST(:s AS uuid), :r, :syn, "
                            ":now, :exp) RETURNING *"
                        ),
                        {
                            "id": str(uuid7(now)),
                            "t": p.tenant_id,
                            "u": p.user_id,
                            "s": scan_id,
                            "r": region_code,
                            "syn": p.is_demo,
                            "now": now,
                            "exp": now + timedelta(days=self.s.voice_retention_days),
                        },
                    )  # fmt: skip
                )
                .mappings()
                .one()
            )
        log.info("voice_conversation_created", conversation_id=str(row["id"]))
        return self._conversation_view(dict(row), [])

    async def list_conversations(self, p: Principal | None) -> list[dict[str, Any]]:
        p = self._enabled(p)
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM voice_conversations WHERE user_id = CAST(:u AS uuid) "
                            "ORDER BY created_at DESC LIMIT :n"
                        ),
                        {"u": p.user_id, "n": LIST_LIMIT},
                    )
                )
                .mappings()
                .all()
            )
        return [self._conversation_view(dict(r), None) for r in rows]

    async def get_conversation(self, p: Principal | None, conversation_id: str) -> dict[str, Any]:
        p = self._enabled(p)
        conv = await self._own_conversation(p, conversation_id)
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            turns = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM voice_turns WHERE conversation_id = CAST(:c AS uuid) "
                            "ORDER BY seq"
                        ),
                        {"c": conversation_id},
                    )
                )
                .mappings()
                .all()
            )
        views = [await self._fresh_view(dict(t)) for t in turns]
        return self._conversation_view(conv, views)

    async def delete_conversation(self, p: Principal | None, conversation_id: str) -> None:
        p = self._enabled(p)
        if not _UUID.fullmatch(conversation_id):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            gone = await db.execute(
                text("DELETE FROM voice_conversations WHERE id = CAST(:c AS uuid)"),
                {"c": conversation_id},
            )
        if gone.rowcount == 0:  # type: ignore[attr-defined]
            raise AppError(404, "not_found")
        log.info("voice_conversation_deleted", conversation_id=conversation_id)

    async def _own_conversation(self, p: Principal, conversation_id: str) -> dict[str, Any]:
        if not _UUID.fullmatch(conversation_id):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text("SELECT * FROM voice_conversations WHERE id = CAST(:c AS uuid)"),
                        {"c": conversation_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:  # RLS: another farmer's conversation is indistinguishable from missing
            raise AppError(404, "not_found")
        return dict(row)

    # --- turns: request side --------------------------------------------------------------------
    async def add_turn(
        self,
        p: Principal | None,
        conversation_id: str,
        *,
        idempotency_key: str,
        request_id: str,
        audio_parts: list[tuple[bytes, str]] | None = None,
        text_in: str | None = None,
        answer_option_id: str | None = None,
        image: bytes | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """(reply, created). A repeated Idempotency-Key returns the first turn and runs nothing."""
        p = self._enabled(p)
        if not _IDEM.fullmatch(idempotency_key or ""):
            raise AppError(422, "idempotency_key_invalid")
        audio_parts = [(data, kind) for data, kind in (audio_parts or []) if data]
        if len(audio_parts) > self.max_segments:
            raise AppError(413, "audio_too_large")
        kind = self._kind(bool(audio_parts), text_in, answer_option_id)
        conv = await self._own_conversation(p, conversation_id)
        existing = await self._turn_by_key(p, idempotency_key)
        if existing is not None:
            return {"turn_id": str(existing["id"]), "status": existing["status"]}, False
        if conv["status"] != "open" or conv["expires_at"] <= utcnow():
            raise AppError(409, "conversation_closed")
        words = ""
        if kind == "audio":
            if not self.stt.accepts_audio:
                raise AppError(422, "audio_not_accepted")
            if not await self.consent_granted(p):
                raise AppError(403, "consent_required")
        elif kind == "text":
            words = (text_in or "").strip()
            if not words or len(words) > MAX_TEXT_CHARS:
                raise AppError(422, "text_invalid")
        turn_id = await self._insert_turn(p, conv, idempotency_key, kind, answer_option_id, image)
        if turn_id is None:  # a parallel request with the same key won
            again = await self._turn_by_key(p, idempotency_key)
            if again is None:
                raise AppError(409, "conflict")
            return {"turn_id": str(again["id"]), "status": again["status"]}, False
        job = TurnJob(
            turn_id=turn_id, conversation_id=conversation_id, principal=p, kind=kind,
            region_code=conv["region_code"], request_id=request_id, text=words,
            answer_option_id=answer_option_id, audio_parts=audio_parts, image=image or b"",
        )  # fmt: skip
        self._start(job)
        return {"turn_id": turn_id, "status": "queued"}, True

    @staticmethod
    def _kind(audio: bool, text_in: str | None, answer: str | None) -> str:
        typed = (text_in or "").strip()
        given = [k for k, v in (("audio", audio), ("text", typed), ("answer", answer)) if v]
        if not given:
            raise AppError(422, "turn_empty")
        if len(given) > 1:
            raise AppError(422, "turn_ambiguous")
        return given[0]

    async def _turn_by_key(self, p: Principal, key: str) -> dict[str, Any] | None:
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text(
                            "SELECT id, status FROM voice_turns WHERE user_id = CAST(:u AS uuid) "
                            "AND idempotency_key = :k"
                        ),
                        {"u": p.user_id, "k": key},
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def _insert_turn(
        self,
        p: Principal,
        conv: dict[str, Any],
        key: str,
        kind: str,
        answer_option_id: str | None,
        image: bytes | None,
    ) -> str | None:
        """Ownership was checked under the farmer's own row-level security above. The insert runs
        as SYSTEM only to lock the conversation row (so turn numbers never collide); every value
        written comes from the verified principal, never from the request."""
        turn_id = str(uuid7(utcnow()))
        async with system_scope(self.engine) as db:
            await db.execute(
                text("SELECT 1 FROM voice_conversations WHERE id = CAST(:c AS uuid) FOR UPDATE"),
                {"c": str(conv["id"])},
            )
            if kind == "answer":
                await self._check_answer(db, str(conv["id"]), answer_option_id or "")
            seq = (
                await db.execute(
                    text(
                        "SELECT COALESCE(max(seq), 0) + 1 FROM voice_turns "
                        "WHERE conversation_id = CAST(:c AS uuid)"
                    ),
                    {"c": str(conv["id"])},
                )
            ).scalar_one()
            inserted = await db.execute(
                text(
                    "INSERT INTO voice_turns (id, conversation_id, tenant_id, user_id, seq, "
                    "idempotency_key, input_kind, has_audio, answer_option_id, synthetic) VALUES "
                    "(CAST(:id AS uuid), CAST(:c AS uuid), :t, CAST(:u AS uuid), :seq, :k, :kind, "
                    ":audio, :opt, :syn) ON CONFLICT (user_id, idempotency_key) DO NOTHING "
                    "RETURNING id"
                ),
                {
                    "id": turn_id, "c": str(conv["id"]), "t": p.tenant_id, "u": p.user_id,
                    "seq": seq, "k": key, "kind": kind, "audio": kind == "audio",
                    "opt": answer_option_id if kind == "answer" else None, "syn": p.is_demo,
                },
            )  # fmt: skip
            created = inserted.first() is not None
        log.info("voice_turn_created", turn_id=turn_id, kind=kind, has_image=bool(image))
        return turn_id if created else None

    async def _check_answer(self, db: AsyncSession, conversation_id: str, option_id: str) -> None:
        """The option must belong to the latest question, and that question must be unanswered."""
        last = (
            await db.execute(
                text(
                    "SELECT action, question_id FROM voice_turns "
                    "WHERE conversation_id = CAST(:c AS uuid) ORDER BY seq DESC LIMIT 1"
                ),
                {"c": conversation_id},
            )
        ).first()
        question = self.bank.get(last[1]) if last and last[0] == "ask" else None
        if not _OPTION.fullmatch(option_id) or question is None or not question.option(option_id):
            raise AppError(422, "answer_invalid")

    # --- turns: read side -----------------------------------------------------------------------
    async def get_turn(self, p: Principal | None, turn_id: str) -> dict[str, Any]:
        p = self._enabled(p)
        if not _UUID.fullmatch(turn_id):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text("SELECT * FROM voice_turns WHERE id = CAST(:i AS uuid)"),
                        {"i": turn_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise AppError(404, "not_found")
        return await self._fresh_view(dict(row))

    async def _fresh_view(self, row: dict[str, Any]) -> dict[str, Any]:
        """A turn stuck past STALE_AFTER (for example the server restarted) is closed as timeout,
        so the phone stops waiting and offers to try again."""
        if (
            row["status"] in ("queued", "transcribed")
            and utcnow() - row["created_at"] > STALE_AFTER
        ):
            await self._fail(str(row["id"]), "timeout", only_if_running=True)
            row = {**row, "status": "failed", "error_code": "timeout"}
        return self.turn_view(row)

    def turn_view(self, row: dict[str, Any]) -> dict[str, Any]:
        reply: dict[str, Any] = row.get("reply") or {}
        transcript = None
        if row.get("transcript_enc"):
            try:
                transcript = security.decrypt(
                    self.s.secret_key, TRANSCRIPT_PURPOSE, row["transcript_enc"]
                )
            except ValueError:
                transcript = None  # the key changed: never show garbage
        advice = reply.get("advice")
        return {
            "id": str(row["id"]),
            "conversation_id": str(row["conversation_id"]),
            "seq": row["seq"],
            "status": row["status"],
            "input": row["input_kind"],
            "transcript": transcript,
            "action": row.get("action"),
            "question": reply.get("question"),
            "diagnosis": reply.get("diagnosis"),
            "disease": reply.get("disease"),
            "advice": advice,
            "advice_source": reply.get("advice_source"),
            "citations": self.scans.citations_view(list(row.get("citations") or [])),
            "escalation": reply.get("escalation"),
            "error_code": row.get("error_code"),
            "reviewed_by_agronomist": False,
            "kb_version": self.scans.kb.version,
            "created_at": _iso(row.get("created_at")),
            "synthetic": bool(row.get("synthetic")),
        }

    def _conversation_view(
        self, row: dict[str, Any], turns: list[dict[str, Any]] | None
    ) -> dict[str, Any]:
        view: dict[str, Any] = {
            "id": str(row["id"]),
            "status": row["status"],
            "region_code": row["region_code"],
            "scan_id": str(row["scan_id"]) if row.get("scan_id") else None,
            "clarify_count": row["clarify_count"],
            "created_at": _iso(row["created_at"]),
            "expires_at": _iso(row["expires_at"]),
            "synthetic": bool(row.get("synthetic")),
        }
        if turns is not None:
            view["turns"] = turns
        return view

    def help_contacts(self, p: Principal | None, region: str) -> dict[str, Any]:
        self._enabled(p)
        if region not in outbreak_rules.DIVISIONS:
            raise AppError(422, "region_invalid")
        # No call-centre number is shown until one is verified from an official source (plan D5):
        # a wrong number is worse than none.
        return {
            "region": region,
            "call_centre": None,
            "office_guidance_bn": OFFICE_GUIDANCE[0],
            "office_guidance_en": OFFICE_GUIDANCE[1],
        }

    # --- background ----------------------------------------------------------------------------
    def _start(self, job: TurnJob) -> None:
        task = asyncio.create_task(self._run(job), name=f"voice-turn-{job.turn_id}")
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        self._running[task] = job.turn_id
        task.add_done_callback(lambda done: self._running.pop(done, None))

    async def drain(self) -> None:
        """Wait for running turns (tests and graceful shutdown)."""
        while self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)

    async def aclose(self, grace_s: float = SHUTDOWN_GRACE_S) -> None:
        """Let running answers finish, then stop the rest and say so. Workers are recycled about
        every 1,000 requests, so cancelling at once lost farmers' questions (load run, D-063)."""
        if self._pending:
            await asyncio.wait(list(self._pending), timeout=grace_s)
        left = dict(self._running)
        for task in left:
            task.cancel()
        await asyncio.gather(*left, return_exceptions=True)
        for turn_id in left.values():
            try:  # the phone stops waiting and offers to try again
                await self._fail(turn_id, "timeout", only_if_running=True)
            except Exception as exc:  # no database either: STALE_AFTER closes the turn later
                log.warning("voice_turn_not_closed", error_type=type(exc).__name__)

    async def _run(self, job: TurnJob) -> None:
        async with self._slots:
            started = time.monotonic()
            try:
                await self._pipeline(job, started)
            except Exception as exc:  # a turn must end in a state the phone understands
                log.error("voice_turn_crashed", turn_id=job.turn_id, error_type=type(exc).__name__)
                await self._fail(job.turn_id, "llm_unavailable", only_if_running=True)
            finally:
                job.audio_parts = []  # drop the bytes as soon as the turn ends
                job.image = b""

    async def _pipeline(self, job: TurnJob, started: float) -> None:
        words = await self._words(job)
        if words is None:
            return  # failed and recorded
        job.audio_parts = []  # transcribed: the audio is no longer needed
        await self._save_transcript(job.turn_id, words)
        conv = await self._conversation(job.conversation_id)
        evidence = await self._photo_evidence(job, conv)
        job.image = b""
        clean = voice_policy.scrub(words)
        risks = voice_policy.risk_flags(words)
        option = self._option(job.answer_option_id)
        intent, model = await self._intent(job, clean, risks, evidence, conv)
        # without the model's guess, the farmer's own words (BRRI symptom phrases) pick the question
        heard = voice_policy.symptom_candidates(clean, self.bank) if job.kind != "answer" else ()
        state = TurnState(
            intent=intent.intent,
            candidates=intent.candidates or heard or tuple(conv["agent_candidates"]),
            band=intent.band,
            photo_disease=evidence.disease,
            photo_band=evidence.band,
            answer_points_to=option.points_to if option else None,
            suggested_question=intent.question_id,
            risks=risks,
            clarify_count=conv["clarify_count"],
            not_sure_count=conv["not_sure_count"],
            asked=frozenset(conv["asked_question_ids"] or ()),
            known_disease=conv["disease"],
            seed=_seed(job.turn_id),
        )
        decision = voice_policy.next_action(state, self.bank, self.diseases)
        await self._finish(job, decision, state, evidence, clean, model, started)

    async def _words(self, job: TurnJob) -> str | None:
        if job.kind == "text":
            return job.text
        if job.kind == "answer":
            option = self._option(job.answer_option_id)
            return option.text_bn if option else ""
        # every piece at once (each <= 28 s, one STT call), joined back in recording order
        results = await asyncio.gather(
            *(self.stt.transcribe(data, kind) for data, kind in job.audio_parts),
            return_exceptions=True,
        )
        texts: list[str] = []
        for res in results:
            if isinstance(res, SttUnavailableError):
                await self._fail(
                    job.turn_id, "cap_reached" if res.reason == "daily_cap" else "stt_unavailable"
                )
                return None
            if isinstance(res, SttUnclearError):
                continue  # a silent piece (a pause) is skipped; the rest still counts
            if isinstance(res, BaseException):
                raise res
            texts.append(res.text.strip())
        words = " ".join(t for t in texts if t)
        if not words:
            await self._fail(job.turn_id, "unclear_audio")
            return None
        return words[:MAX_TRANSCRIPT_CHARS]

    def _option(self, option_id: str | None) -> voice_policy.Option | None:
        if not option_id:
            return None
        question = self.bank.get(option_id.split(".", 1)[0])
        return question.option(option_id) if question else None

    async def _photo_evidence(self, job: TurnJob, conv: dict[str, Any]) -> Evidence:
        view: dict[str, Any] | None = None
        if job.image:
            try:
                view = await self.scans.create(
                    job.principal, image=job.image, region_code=job.region_code,
                    idempotency_key=f"voice-{job.turn_id}"[:80], request_id=job.request_id,
                )  # fmt: skip
            except AppError as exc:  # unreadable photo: carry on from the words
                log.info("voice_photo_rejected", turn_id=job.turn_id, code=exc.code)
        elif conv["scan_id"]:
            view = await self._scan_view(job.principal, str(conv["scan_id"]))
        if view is None:
            return Evidence()
        diagnosed = view.get("status") == "diagnosed"
        return Evidence(
            disease=view.get("disease") if diagnosed else None,
            band=view.get("confidence_band") if diagnosed else None,
            view=view,
        )

    async def _scan_view(self, p: Principal, scan_id: str) -> dict[str, Any] | None:
        try:
            return await self.scans.get(p, scan_id)
        except AppError:
            return None  # the scan was deleted since: carry on from the words

    async def _intent(
        self,
        job: TurnJob,
        clean: str,
        risks: frozenset[str],
        evidence: Evidence,
        conv: dict[str, Any],
    ) -> tuple[IntentReply, str | None]:
        """The model is asked only when its answer can matter: not for a tapped answer (the bank
        decides) and not when risk words already force a hand-over."""
        if job.kind == "answer":
            return IntentReply("answer", (), None, None), None
        if risks & _HANDOVER_RISKS:
            return IntentReply("unclear", (), None, None), None
        photo = f"{evidence.disease} ({evidence.band})" if evidence.disease else None
        try:
            reply = await self.llm.intent(
                clean,
                diseases=self.scans.kb.diseases,
                questions=[(q.id, q.text_bn) for q in self.bank.questions],
                photo=photo,
                previous=conv["previous"],
            )
        except LlmUnavailableError as exc:
            log.info("voice_intent_unavailable", turn_id=job.turn_id, reason=exc.reason)
            return IntentReply("unclear", (), None, None), None  # the curated questions still work
        parsed = voice_policy.parse_intent(reply.data, self.diseases, self.bank.ids)
        return parsed, reply.model

    async def _finish(
        self,
        job: TurnJob,
        decision: Decision,
        state: TurnState,
        evidence: Evidence,
        clean: str,
        model: str | None,
        started: float,
    ) -> None:
        reply: dict[str, Any] = {"agent": {"candidates": list(state.candidates)}}
        citations: list[str] = []
        prompt_version = INTENT_PROMPT_VERSION if model else None
        if evidence.view is not None:
            reply["diagnosis"] = self._diagnosis(evidence.view)
        if decision.action == "ask" and decision.question_id:
            question = self.bank.get(decision.question_id)
            reply["question"] = question.view(_seed(job.turn_id)) if question else None
        elif decision.action == "advise" and decision.disease:
            names = self.scans.kb.diseases.get(decision.disease, {})
            # the screen names the disease even when there is no photo (advice from words/answer)
            reply["disease"] = {
                "code": decision.disease, "bn": names.get("bn"), "en": names.get("en")
            }  # fmt: skip
            advice, citations, source = await self._advice(decision.disease, evidence, clean)
            reply["advice"] = advice or None
            reply["advice_source"] = source
            if source == "llm":
                prompt_version = (
                    f"{prompt_version or ''}+{self.scans.prompt_version(clean)}".lstrip("+")
                )
        if decision.reason:
            key: str = decision.reason
            if key == "risk_words" and "health" in state.risks:
                key = "risk_words_health"  # a person comes first: hospital before the crop
            bn, en = ESCALATION_TEXT[key]
            reply["escalation"] = {"reason": decision.reason, "message_bn": bn, "message_en": en}
        latency_ms = int((time.monotonic() - started) * 1000)
        async with system_scope(self.engine) as db:
            await db.execute(
                text(
                    "UPDATE voice_turns SET status = 'done', action = :a, question_id = :q, "
                    "reply = CAST(:r AS jsonb), citations = :c, scan_id = CAST(:s AS uuid), "
                    "model = :m, prompt_version = :pv, latency_ms = :lat, updated_at = now() "
                    "WHERE id = CAST(:i AS uuid) AND status IN ('queued','transcribed')"
                ),
                {
                    "a": decision.action, "q": decision.question_id,
                    "r": json.dumps(reply, ensure_ascii=False), "c": citations,
                    "s": (evidence.view or {}).get("id") if job.image else None,
                    "m": (model or "")[:120] or None, "pv": prompt_version,
                    "lat": min(latency_ms, 600_000), "i": job.turn_id,
                },
            )  # fmt: skip
            await self._update_conversation(db, job.conversation_id, decision)
        log.info(
            "voice_turn_done",
            turn_id=job.turn_id,
            action=decision.action,
            reason=decision.reason,
            latency_ms=latency_ms,
        )

    async def _advice(
        self, disease: str, evidence: Evidence, clean: str
    ) -> tuple[dict[str, Any], list[str], str]:
        view = evidence.view or {}
        if view.get("disease") == disease and view.get("advice"):
            # the photo's own scan already produced checked advice for this disease: reuse it
            advice = dict(view["advice"])
            return advice, list(advice.get("citations") or []), str(view.get("advice_source"))
        return await self.scans.make_advice(
            disease, question=clean or None, from_photo=bool(view.get("disease"))
        )

    def _diagnosis(self, view: dict[str, Any]) -> dict[str, Any]:
        return {
            "scan_id": view.get("id"),
            "status": view.get("status"),
            "disease": view.get("disease"),
            "disease_bn": view.get("disease_bn"),
            "disease_en": view.get("disease_en"),
            "confidence_band": view.get("confidence_band"),
            "reason": view.get("reason"),
        }

    async def _update_conversation(
        self, db: AsyncSession, conversation_id: str, decision: Decision
    ) -> None:
        query = _CONVERSATION_UPDATES.get(decision.action)
        if query is None:  # out_of_scope: nothing to remember
            return
        await db.execute(
            text(query), {"c": conversation_id, "q": decision.question_id, "d": decision.disease}
        )

    async def _conversation(self, conversation_id: str) -> dict[str, Any]:
        """Conversation state plus what earlier turns asked and answered (for the model's context)
        and the candidates the last question was chosen for (so 'I don't know' keeps the thread)."""
        async with system_scope(self.engine) as db:
            conv = (
                (
                    await db.execute(
                        text("SELECT * FROM voice_conversations WHERE id = CAST(:c AS uuid)"),
                        {"c": conversation_id},
                    )
                )
                .mappings()
                .one()
            )
            turns = (
                (
                    await db.execute(
                        text(
                            "SELECT action, question_id, answer_option_id, reply FROM voice_turns "
                            "WHERE conversation_id = CAST(:c AS uuid) AND status = 'done' "
                            "ORDER BY seq"
                        ),
                        {"c": conversation_id},
                    )
                )
                .mappings()
                .all()
            )
        previous: list[tuple[str, str]] = []
        candidates: list[str] = []
        for turn in turns:
            reply: Mapping[str, Any] = turn["reply"] or {}
            if turn["action"] == "ask":
                question = self.bank.get(turn["question_id"])
                candidates = list((reply.get("agent") or {}).get("candidates") or [])
                if question:
                    previous.append((question.text_bn, ""))
            option = self._option(turn["answer_option_id"])
            if option and previous:
                previous[-1] = (previous[-1][0], option.text_bn)
        return {**dict(conv), "previous": previous[-2:], "agent_candidates": candidates}

    async def _save_transcript(self, turn_id: str, words: str) -> None:
        sealed = security.encrypt(self.s.secret_key, TRANSCRIPT_PURPOSE, words)
        async with system_scope(self.engine) as db:
            await db.execute(
                text(
                    "UPDATE voice_turns SET transcript_enc = :t, status = 'transcribed', "
                    "updated_at = now() WHERE id = CAST(:i AS uuid) AND status = 'queued'"
                ),
                {"t": sealed, "i": turn_id},
            )

    async def _fail(self, turn_id: str, code: str, *, only_if_running: bool = False) -> None:
        query = _FAIL_RUNNING if only_if_running else _FAIL_ANY
        async with system_scope(self.engine) as db:
            await db.execute(text(query), {"e": code, "i": turn_id})
        log.info("voice_turn_failed", turn_id=turn_id, error_code=code)


async def purge_expired(engine: AsyncEngine, now: datetime | None = None) -> dict[str, int]:
    """Daily clean-up: expired conversations go (their turns cascade); turns stuck past
    STALE_AFTER are closed as timeout. Returns counts only."""
    now = now or utcnow()
    async with system_scope(engine) as db:
        gone = await db.execute(
            text("DELETE FROM voice_conversations WHERE expires_at <= :now"), {"now": now}
        )
        stale = await db.execute(
            text(
                "UPDATE voice_turns SET status = 'failed', error_code = 'timeout', action = NULL, "
                "updated_at = now() WHERE status IN ('queued','transcribed') AND created_at < :cut"
            ),
            {"cut": now - STALE_AFTER},
        )
    counts = {
        "conversations_deleted": int(gone.rowcount or 0),  # type: ignore[attr-defined]
        "turns_timed_out": int(stale.rowcount or 0),  # type: ignore[attr-defined]
    }
    log.info("voice_purge", **counts)
    return counts


__all__ = ["Evidence", "TurnJob", "VoiceAgent", "load_bank", "purge_expired"]
