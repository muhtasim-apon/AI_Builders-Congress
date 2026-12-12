"""Voice agent orchestration (plan.md P5, Appendix C). The LLM suggests; `voice_policy` decides.

Two halves, so that audio never leaves this process except to the STT provider (DECISIONS D-043):
- `submit_turn` runs inside the request: audio -> `SttService` (memory only, never stored, never
  queued: arq job arguments live in Redis) -> scrub -> encrypt -> a `queued` turn row;
- `process_turn` is the `voice_turn` job: decrypt -> (photo result from the farmer's own scan) ->
  intent (LLM, skipped for button answers and for risk words) -> `next_action` -> advice through the
  existing KB search + validator + static-card fallback -> `done` turn row. Never raises to arq.
Only scrubbed text is stored (encrypted) or shown to the LLM. Nothing here can send an alert, name a
chemical or read another farmer's data: the reply only ever holds bank questions, KB-cited advice,
approved alerts for the farmer's own division, or a reason code.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import consent_texts, security
from app.core.authz import Principal, Resource, authorize
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.tenancy import db_context_for
from app.db.session import session_scope, system_scope
from app.domain import outbreak_rules, voice_policy
from app.domain.voice_policy import NextAction, Question
from app.services.llm import (
    ADVICE_PROMPT_VERSION,
    ADVICE_QUESTION_PROMPT_VERSION,
    INTENT_PROMPT_VERSION,
    LlamaService,
    LlmUnavailableError,
)
from app.services.scans import ScanService, load_kb
from app.services.stt import SttService, SttUnavailableError

BANK_FILE = Path(__file__).resolve().parent.parent / "data" / "clarify_questions.json"
TRANSCRIPT_PURPOSE = "voice_transcript"
MIN_BANGLA_RATIO = 0.5  # below this the server transcript is treated as misheard
MAX_TEXT_CHARS = 2000
STUCK_AFTER = timedelta(minutes=10)
_IDEM = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
log = get_logger("cg.voice")


@lru_cache
def load_bank(path: Path = BANK_FILE) -> dict[str, Question]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return voice_policy.parse_bank(raw, load_kb().disease_codes)


@dataclass(frozen=True)
class Photo:
    status: str  # diagnosed | healthy | not_sure
    disease: str | None
    band: str | None
    reason: str | None


@dataclass(frozen=True)
class TurnContext:
    tenant_id: str
    region_code: str
    transcript: str  # scrubbed; "" for a button answer
    answer: tuple[str, str] | None
    photo: Photo | None
    asked: tuple[str, ...]
    not_sure_count: int


@dataclass
class TurnResult:
    action: str
    reason: str
    question_id: str | None
    reply: dict[str, Any]
    citations: list[str] = field(default_factory=list)
    model: str | None = None
    prompt_versions: list[str] = field(default_factory=list)

    @property
    def prompt_version(self) -> str | None:
        return "+".join(self.prompt_versions)[:40] or None


class VoiceAgent:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        llm: LlamaService,
        stt: SttService,
        scans: ScanService,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.llm = llm
        self.stt = stt
        self.scans = scans
        self.kb = scans.kb
        self.bank = load_bank()

    # -- deciding one turn (no DB except approved alerts) -----------------------------------------
    async def decide(self, ctx: TurnContext) -> TurnResult:
        transcript = ctx.transcript
        data: dict[str, Any] = {}
        model: str | None = None
        versions: list[str] = []
        # Risk words and "talk to a person" escalate in code; the LLM is not even asked.
        needs_llm = (
            ctx.answer is None
            and bool(transcript)
            and voice_policy.risk_reason(transcript) is None
            and not voice_policy.asks_for_human(transcript)
        )
        if needs_llm:
            try:
                reply = await self.llm.intent(
                    transcript,
                    diseases={code: names["bn"] for code, names in self.kb.diseases.items()},
                    question_ids=list(self.bank),
                    photo_label=_photo_label(ctx.photo),
                )
                data, model = reply.data or {}, reply.model
                versions.append(INTENT_PROMPT_VERSION)
            except LlmUnavailableError as exc:
                model = f"unavailable:{exc.reason}"[:120]
        photo = ctx.photo
        state = voice_policy.make_state(
            transcript=transcript,
            intent=data.get("intent"),
            candidates=data.get("candidates"),
            known=self.kb.disease_codes,
            photo_status=photo.status if photo else None,
            photo_disease=photo.disease if photo else None,
            photo_band=photo.band if photo else None,
            photo_reason=photo.reason if photo else None,
            answer=ctx.answer,
            asked=ctx.asked,
            not_sure_count=ctx.not_sure_count,
        )
        decided = voice_policy.next_action(state, self.bank)
        result = TurnResult(
            action=decided.action,
            reason=decided.reason,
            question_id=decided.question_id,
            reply={"action": decided.action, "reason": decided.reason},
            model=model,
            prompt_versions=versions,
        )
        if decided.action == "ask" and decided.question_id:
            result.reply["question"] = self._question_view(self.bank[decided.question_id])
        elif decided.action == "advise" and decided.disease:
            await self._advise(result, decided, transcript)
        elif decided.action == "area_alerts":
            result.reply["alerts"] = await self.area_alerts(ctx.tenant_id, ctx.region_code)
        return result

    async def _advise(self, result: TurnResult, decided: NextAction, transcript: str) -> None:
        disease = decided.disease or ""
        result.reply.update({"disease": disease, "basis": decided.basis, "band": decided.band})
        if disease == voice_policy.HEALTHY:
            return
        names = self.kb.diseases[disease]
        result.reply.update({"disease_bn": names["bn"], "disease_en": names["en"]})
        advice, citations, source = await self.scans.make_advice(disease, question=transcript)
        result.reply["advice"] = advice or None
        result.reply["advice_source"] = source
        result.citations = citations
        if source == "llm":
            result.prompt_versions.append(
                ADVICE_QUESTION_PROMPT_VERSION if transcript else ADVICE_PROMPT_VERSION
            )
            result.model = self.llm.settings.llm_model

    @staticmethod
    def _question_view(q: Question) -> dict[str, Any]:
        return {
            "id": q.id,
            "text": dict(q.text),
            "options": [{"id": o.id, "text": dict(o.text)} for o in q.options],
        }

    async def area_alerts(self, tenant_id: str, region_code: str) -> list[dict[str, Any]]:
        """Approved (human-reviewed) alerts for the farmer's own division only. Read-only."""
        async with system_scope(self.engine) as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM outbreak_alerts WHERE tenant_id = :t AND "
                            "region_code = :r AND status = 'approved' AND created_at >= :since "
                            "ORDER BY created_at DESC LIMIT 5"
                        ),
                        {"t": tenant_id, "r": region_code, "since": utcnow() - timedelta(days=30)},
                    )
                )
                .mappings()
                .all()
            )
        return [self.scans.alert_view(dict(r)) for r in rows]

    # -- request side --------------------------------------------------------------------------
    async def create_conversation(
        self, p: Principal, *, region_code: str, scan_id: str | None = None
    ) -> dict[str, Any]:
        authorize(p, "voice:use", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
        if region_code not in outbreak_rules.DIVISIONS:
            raise AppError(422, "region_invalid")
        if scan_id is not None and not _UUID.match(scan_id):
            raise AppError(422, "scan_invalid")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        expires = utcnow() + timedelta(days=self.settings.voice_retention_days)
        async with session_scope(self.engine, ctx) as db:
            if scan_id is not None and not await _own_scan(db, p.user_id, scan_id):
                raise AppError(422, "scan_invalid")  # someone else's scan looks like a bad id
            row = (
                (
                    await db.execute(
                        text(
                            "INSERT INTO voice_conversations (tenant_id, user_id, scan_id, "
                            "region_code, synthetic, expires_at) VALUES (:t, CAST(:u AS uuid), "
                            "CAST(:s AS uuid), :r, :syn, :exp) RETURNING *"
                        ),
                        {
                            "t": p.tenant_id,
                            "u": p.user_id,
                            "s": scan_id,
                            "r": region_code,
                            "syn": p.is_demo,
                            "exp": expires,
                        },
                    )  # fmt: skip
                )
                .mappings()
                .one()
            )
        return _conversation_view(dict(row))

    async def submit_turn(
        self,
        p: Principal,
        conversation_id: str,
        *,
        idempotency_key: str,
        audio: bytes | None = None,
        text_: str | None = None,
        stt_source: str | None = None,
        answer_option_id: str | None = None,
        scan_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Store a `queued` turn. Returns (turn view, created); enqueue the job only if created."""
        authorize(p, "voice:use", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
        _check_inputs(
            idempotency_key, conversation_id, scan_id, audio, text_, stt_source, answer_option_id
        )
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        existing = await self._find_turn(ctx, p.user_id, idempotency_key)
        if existing is not None:
            return self.turn_view(existing), False
        conversation = await self._conversation(ctx, conversation_id)
        if conversation["status"] != "open":
            raise AppError(409, "conversation_closed")
        # Audio and browser speech recognition both send the voice to a third party (D-043).
        if (audio is not None or stt_source == "browser") and not await self._has_voice_consent(
            ctx, p.user_id
        ):
            raise AppError(403, "consent_required")

        kind, source, transcript = "answer", None, ""
        if audio is not None:
            kind, source = "audio", "server"
            transcript = await self._transcribe(audio)
        elif text_ is not None:
            kind, source, transcript = "text", stt_source, text_
        clean = voice_policy.scrub(transcript)
        sealed = (
            security.encrypt(self.settings.secret_key, TRANSCRIPT_PURPOSE, clean) if clean else None
        )
        async with session_scope(self.engine, ctx) as db:
            if scan_id is not None and not await _own_scan(db, p.user_id, scan_id):
                raise AppError(404, "not_found")
            inserted = (
                (
                    await db.execute(
                        text(
                            "INSERT INTO voice_turns (conversation_id, tenant_id, user_id, "
                            "idempotency_key, input_kind, transcript_enc, stt_source, scan_id, "
                            "answer_option_id, synthetic) VALUES (CAST(:c AS uuid), :t, "
                            "CAST(:u AS uuid), :k, :kind, :enc, :src, CAST(:s AS uuid), :opt, "
                            ":syn) ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING *"
                        ),
                        {
                            "c": conversation_id,
                            "t": p.tenant_id,
                            "u": p.user_id,
                            "k": idempotency_key,
                            "kind": kind,
                            "enc": sealed,
                            "src": source,
                            "s": scan_id,
                            "opt": answer_option_id,
                            "syn": p.is_demo,
                        },
                    )  # fmt: skip
                )
                .mappings()
                .first()
            )
        if inserted is None:  # a concurrent duplicate won the race
            again = await self._find_turn(ctx, p.user_id, idempotency_key)
            if again is None:
                raise AppError(409, "conflict")
            return self.turn_view(again), False
        log.info("voice_turn_queued", input_kind=kind, stt_source=source)
        return self.turn_view(dict(inserted)), True

    async def _transcribe(self, audio: bytes) -> str:
        try:
            heard = await self.stt.transcribe(audio)
        except SttUnavailableError as exc:
            if exc.reason.startswith("audio_"):
                raise AppError(422, "audio_invalid", exc.reason) from exc
            if exc.reason == "empty_transcript":
                raise AppError(422, "not_understood") from exc
            raise AppError(503, "stt_unavailable") from exc
        if heard.bangla_ratio < MIN_BANGLA_RATIO:
            raise AppError(422, "not_understood")
        return heard.text

    async def get_conversation(self, p: Principal, conversation_id: str) -> dict[str, Any]:
        """The conversation and its turns (oldest first). Other farmers' ids answer 404."""
        authorize(p, "voice:use")
        if not _UUID.match(conversation_id or ""):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        conversation = await self._conversation(ctx, conversation_id)
        async with session_scope(self.engine, ctx) as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM voice_turns WHERE conversation_id = CAST(:c AS uuid) "
                            "ORDER BY created_at LIMIT 50"
                        ),
                        {"c": conversation_id},
                    )
                )
                .mappings()
                .all()
            )
        return {
            **_conversation_view(conversation),
            "turns": [self.turn_view(dict(r)) for r in rows],
        }

    async def delete_conversation(self, p: Principal, conversation_id: str) -> None:
        """The farmer deletes a conversation now (turns cascade); no undo, no copy kept."""
        authorize(p, "voice:use")
        if not _UUID.match(conversation_id or ""):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            gone = (
                await db.execute(
                    text(
                        "DELETE FROM voice_conversations WHERE id = CAST(:c AS uuid) RETURNING id"
                    ),
                    {"c": conversation_id},
                )
            ).first()
        if gone is None:
            raise AppError(404, "not_found")
        log.info("voice_conversation_deleted")

    async def get_turn(self, p: Principal, turn_id: str) -> dict[str, Any]:
        authorize(p, "voice:use")
        if not _UUID.match(turn_id or ""):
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
        if row is None:  # RLS hides other farmers' turns: indistinguishable from missing
            raise AppError(404, "not_found")
        return self.turn_view(dict(row))

    def turn_view(self, row: dict[str, Any]) -> dict[str, Any]:
        reply = dict(row.get("reply") or {})
        cites = [c for c in (self.scans.citation_view(i) for i in row.get("citations") or []) if c]
        return {
            "id": str(row["id"]),
            "conversation_id": str(row["conversation_id"]),
            "status": row["status"],
            "input_kind": row["input_kind"],
            "answer_option_id": row.get("answer_option_id"),
            "transcript": self._transcript(row.get("transcript_enc")),
            "action": row.get("action"),
            "reply": reply or None,
            "citations": cites,
            "error_code": row.get("error_code"),
            "created_at": row["created_at"].isoformat(),
            "reviewed_by_agronomist": False,
            "synthetic": bool(row.get("synthetic")),
        }

    def _transcript(self, sealed: str | None) -> str | None:
        if not sealed:
            return None
        return security.decrypt(self.settings.secret_key, TRANSCRIPT_PURPOSE, sealed)

    async def _find_turn(self, ctx: Any, user_id: str, key: str) -> dict[str, Any] | None:
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM voice_turns WHERE user_id = CAST(:u AS uuid) "
                            "AND idempotency_key = :k"
                        ),
                        {"u": user_id, "k": key},
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def _conversation(self, ctx: Any, conversation_id: str) -> dict[str, Any]:
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text("SELECT * FROM voice_conversations WHERE id = CAST(:i AS uuid)"),
                        {"i": conversation_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None or row["expires_at"] <= utcnow():
            raise AppError(404, "not_found")
        return dict(row)

    async def _has_voice_consent(self, ctx: Any, user_id: str) -> bool:
        async with session_scope(self.engine, ctx) as db:
            granted = (
                await db.execute(
                    text(
                        "SELECT granted FROM consents WHERE user_id = CAST(:u AS uuid) "
                        "AND purpose = :p AND text_version = :v"
                    ),
                    {
                        "u": user_id,
                        "p": consent_texts.VOICE_PURPOSE,
                        "v": consent_texts.VOICE_VERSION,
                    },
                )
            ).scalar_one_or_none()
        return granted is True

    # -- job side --------------------------------------------------------------------------------
    async def process_turn(self, turn_id: str) -> str:
        """The `voice_turn` job. Returns the final status; never raises (arq would retry)."""
        started = time.monotonic()
        turn = await self._claim(turn_id)
        if turn is None:
            return "skipped"  # unknown id, or already processed by an earlier run
        try:
            ctx, conversation = await self._context(turn)
            result = await self.decide(ctx)
        except Exception as exc:  # the farmer gets "try again", never a stuck spinner
            log.warning("voice_turn_failed", error_type=type(exc).__name__)
            await self._finish_failed(turn_id, "internal")
            return "failed"
        latency_ms = min(int((time.monotonic() - started) * 1000), 600_000)
        await self._finish_done(turn, conversation, ctx, result, latency_ms)
        log.info(
            "voice_turn_done",
            action=result.action,
            reason=result.reason,
            advice_source=result.reply.get("advice_source"),
            latency_ms=latency_ms,
        )
        return "done"

    async def _claim(self, turn_id: str) -> dict[str, Any] | None:
        if not _UUID.match(turn_id or ""):
            return None
        async with system_scope(self.engine) as db:
            row = (
                (
                    await db.execute(
                        text(
                            "UPDATE voice_turns SET status = 'processing', updated_at = now() "
                            "WHERE id = CAST(:i AS uuid) AND status = 'queued' RETURNING *"
                        ),
                        {"i": turn_id},
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def _context(self, turn: dict[str, Any]) -> tuple[TurnContext, dict[str, Any]]:
        async with system_scope(self.engine) as db:
            conversation = (
                (
                    await db.execute(
                        text("SELECT * FROM voice_conversations WHERE id = :c"),
                        {"c": turn["conversation_id"]},
                    )
                )
                .mappings()
                .one()
            )
            earlier = (
                await db.execute(
                    text(
                        "SELECT action, question_id FROM voice_turns WHERE conversation_id = :c "
                        "AND id <> :i AND status = 'done' ORDER BY created_at"
                    ),
                    {"c": turn["conversation_id"], "i": turn["id"]},
                )
            ).all()
            scan_id = turn.get("scan_id") or (conversation["scan_id"] if not earlier else None)
            photo = await _photo(db, scan_id, turn["user_id"]) if scan_id else None
        asked = tuple(q for action, q in earlier if action == "ask" and q)
        answer = None
        if turn["input_kind"] == "answer":
            # a button answer always answers the most recent question of this conversation
            answer = (asked[-1] if asked else "", turn["answer_option_id"])
        ctx = TurnContext(
            tenant_id=turn["tenant_id"],
            region_code=conversation["region_code"],
            transcript=self._transcript(turn.get("transcript_enc")) or "",
            answer=answer,
            photo=photo,
            asked=asked,
            not_sure_count=sum(1 for action, _ in earlier if action == "not_sure"),
        )
        return ctx, dict(conversation)

    async def _finish_done(
        self,
        turn: dict[str, Any],
        conversation: dict[str, Any],
        ctx: TurnContext,
        result: TurnResult,
        latency_ms: int,
    ) -> None:
        asked = len(ctx.asked) + (1 if result.action == "ask" else 0)
        status = "escalated" if result.action == "escalate" else conversation["status"]
        async with system_scope(self.engine) as db:
            await db.execute(
                text(
                    "UPDATE voice_turns SET status = 'done', action = :a, question_id = :q, "
                    "reply = CAST(:r AS jsonb), citations = :c, model = :m, prompt_version = :pv, "
                    "latency_ms = :l, updated_at = now() WHERE id = :i"
                ),
                {"a": result.action, "q": result.question_id,
                 "r": json.dumps(result.reply, ensure_ascii=False), "c": result.citations,
                 "m": result.model, "pv": result.prompt_version, "l": latency_ms, "i": turn["id"]},
            )  # fmt: skip
            await db.execute(
                text(
                    "UPDATE voice_conversations SET clarify_count = :n, status = :s, "
                    "updated_at = now() WHERE id = :c"
                ),
                {"n": min(asked, voice_policy.MAX_CLARIFY), "s": status, "c": conversation["id"]},
            )

    async def _finish_failed(self, turn_id: str, code: str) -> None:
        async with system_scope(self.engine) as db:
            await db.execute(
                text(
                    "UPDATE voice_turns SET status = 'failed', error_code = :e, updated_at = now() "
                    "WHERE id = CAST(:i AS uuid)"
                ),
                {"e": code, "i": turn_id},
            )

    async def purge(self) -> tuple[int, int]:
        """The daily `purge_voice` job: delete expired conversations (their turns cascade) and fail
        turns stuck in queued/processing, so the phone stops polling. Returns (deleted, failed)."""
        now = utcnow()
        async with system_scope(self.engine) as db:
            deleted = (
                await db.execute(
                    text("DELETE FROM voice_conversations WHERE expires_at <= :now RETURNING id"),
                    {"now": now},
                )
            ).all()
            stuck = (
                await db.execute(
                    text(
                        "UPDATE voice_turns SET status = 'failed', error_code = 'stuck', "
                        "updated_at = now() WHERE status IN ('queued','processing') "
                        "AND updated_at < :cutoff RETURNING id"
                    ),
                    {"cutoff": now - STUCK_AFTER},
                )
            ).all()
        log.info("voice_purge", deleted=len(deleted), stuck=len(stuck))
        return len(deleted), len(stuck)


# ------------------------------------------------------------------------------------------------
def _check_inputs(
    idempotency_key: str,
    conversation_id: str,
    scan_id: str | None,
    audio: bytes | None,
    text_: str | None,
    stt_source: str | None,
    answer_option_id: str | None,
) -> None:
    if not _IDEM.match(idempotency_key or ""):
        raise AppError(422, "idempotency_key_invalid")
    if not _UUID.match(conversation_id or "") or (scan_id and not _UUID.match(scan_id)):
        raise AppError(404, "not_found")
    given = sum(x is not None for x in (audio, text_, answer_option_id))
    if given > 1 or (given == 0 and scan_id is None):  # a photo alone is a valid turn
        raise AppError(422, "one_input_required")
    if stt_source not in (None, "browser") or (stt_source and text_ is None):
        raise AppError(422, "stt_source_invalid")
    if text_ is not None and (not text_.strip() or len(text_) > MAX_TEXT_CHARS):
        raise AppError(422, "text_invalid")
    if answer_option_id is not None and not re.fullmatch(r"[a-z0-9_]{1,40}", answer_option_id):
        raise AppError(422, "answer_invalid")


def _photo_label(photo: Photo | None) -> str | None:
    if photo is None:
        return None
    if photo.status == "diagnosed":
        return f"{photo.disease} ({photo.band})"
    return photo.status if photo.status != "not_sure" else f"not_sure ({photo.reason})"


async def _own_scan(db: Any, user_id: str, scan_id: str) -> bool:
    found = await db.execute(
        text("SELECT 1 FROM scans WHERE id = CAST(:s AS uuid) AND user_id = CAST(:u AS uuid)"),
        {"s": scan_id, "u": user_id},
    )
    return found.first() is not None


async def _photo(db: Any, scan_id: Any, user_id: Any) -> Photo | None:
    row = (
        await db.execute(
            text(
                "SELECT status, disease, confidence_band, reason FROM scans "
                "WHERE id = :s AND user_id = :u"
            ),
            {"s": scan_id, "u": user_id},
        )
    ).first()
    if row is None:
        return None
    return Photo(status=row[0], disease=row[1], band=row[2], reason=row[3])


def _conversation_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "region_code": row["region_code"],
        "scan_id": str(row["scan_id"]) if row.get("scan_id") else None,
        "clarify_count": row["clarify_count"],
        "created_at": row["created_at"].isoformat(),
        "expires_at": row["expires_at"].isoformat(),
        "synthetic": bool(row.get("synthetic")),
    }
