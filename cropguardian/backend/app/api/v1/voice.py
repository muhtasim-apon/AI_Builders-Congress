"""Voice agent and help endpoints (plan.md P6, Appendix C). Farmers only; staff never read these.

GET    /api/v1/voice/config                  is voice on, limits, consent state (farmer)
GET    /api/v1/voice/consent                 the separate voice consent text + state
PUT    /api/v1/voice/consent                 grant / withdraw it (audit-logged)
POST   /api/v1/voice/conversations           start one (optional own scan_id) -> 201
GET    /api/v1/voice/conversations/{id}      the conversation and its turns
DELETE /api/v1/voice/conversations/{id}      delete it now (turns cascade) -> 204
POST   /api/v1/voice/turns                   multipart: conversation_id + ONE of audio (WAV) /
                                             text / answer_option_id (+ optional own scan_id);
                                             Idempotency-Key header -> 202 with the queued turn
GET    /api/v1/voice/turns/{id}              poll a turn (the phone asks every 2 s)
GET    /api/v1/help/contacts?region=BD-X     verified help numbers + office guidance (any user)

The turn upload has a FIXED path so the body-size override stays exact-path (D-047). With
VOICE_MODE=off every voice route except /voice/config answers 404.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from redis.exceptions import RedisError

from app.api import deps
from app.core.authz import Principal, Resource, authorize, principal_from_session
from app.core.clock import utcnow
from app.core.errors import AppError
from app.core.logging import get_logger
from app.domain import outbreak_rules
from app.jobs.worker import enqueue_voice_turn
from app.services.voice_agent import VoiceAgent

router = APIRouter(prefix="/api/v1", dependencies=deps.COMMON_DEPS, tags=["voice"])
HELP_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "help_contacts.json"
WAV_TYPES = frozenset({"audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"})
log = get_logger("cg.voice.api")


async def principal_dep(session: deps.ReqSession) -> Principal:
    return principal_from_session(session, utcnow())


Me = Annotated[Principal, Depends(principal_dep)]


async def farmer_dep(p: Me) -> Principal:
    """Authorize BEFORE any body is parsed (deny-first, as for scans)."""
    authorize(p, "voice:use", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
    return p


Farmer = Annotated[Principal, Depends(farmer_dep)]


async def voice_dep(p: Farmer, container: deps.Ctn) -> VoiceAgent:
    if container.settings.voice_mode == "off" or container.voice is None:
        raise AppError(404, "not_found")  # the kill switch hides the feature entirely
    return container.voice


Voice = Annotated[VoiceAgent, Depends(voice_dep)]


class ConsentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    granted: bool


class ConversationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region_code: str = Field(max_length=8)
    scan_id: str | None = Field(default=None, max_length=36)


# --- config and consent ---------------------------------------------------------------------------
@router.get("/voice/config")
async def voice_config(p: Farmer, container: deps.Ctn) -> dict[str, Any]:
    s = container.settings
    server_stt = container.stt is not None and container.stt.configured
    return {
        "mode": s.voice_mode,
        "enabled": s.voice_mode != "off",
        "server_stt": server_stt,
        "max_seconds": s.voice_max_seconds,
        "max_audio_kb": s.voice_max_audio_kb,
        "retention_days": s.voice_retention_days,
        "consent_granted": (await container.users.voice_consent(p))["granted"],
    }


@router.get("/voice/consent")
async def get_voice_consent(p: Farmer, container: deps.Ctn) -> dict[str, Any]:
    return await container.users.voice_consent(p)


@router.put("/voice/consent")
async def put_voice_consent(
    body: ConsentIn, p: Farmer, container: deps.Ctn, info: deps.Info
) -> dict[str, Any]:
    return await container.users.set_voice_consent(p, info, granted=body.granted)


# --- conversations --------------------------------------------------------------------------------
@router.post("/voice/conversations", status_code=201)
async def create_conversation(
    body: ConversationIn, p: Farmer, voice: Voice, container: deps.Ctn
) -> dict[str, Any]:
    await container.limiter.enforce("voice_conversation", p.user_id)
    return await voice.create_conversation(p, region_code=body.region_code, scan_id=body.scan_id)


@router.get("/voice/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, p: Farmer, voice: Voice) -> dict[str, Any]:
    return await voice.get_conversation(p, conversation_id)


@router.delete("/voice/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, p: Farmer, voice: Voice) -> Response:
    await voice.delete_conversation(p, conversation_id)
    return Response(status_code=204)


# --- turns ------------------------------------------------------------------------------------
@router.post("/voice/turns", status_code=202)
async def create_turn(
    p: Farmer,
    voice: Voice,
    container: deps.Ctn,
    conversation_id: Annotated[str, Form(max_length=36)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", max_length=80)],
    audio: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str | None, Form(max_length=2000)] = None,
    stt_source: Annotated[Literal["browser"] | None, Form()] = None,
    answer_option_id: Annotated[str | None, Form(max_length=40)] = None,
    scan_id: Annotated[str | None, Form(max_length=36)] = None,
) -> dict[str, Any]:
    await container.limiter.enforce("voice_turn", p.user_id)
    raw = await _read_wav(audio, container.settings.voice_max_audio_kb * 1024)
    turn, created = await voice.submit_turn(
        p,
        conversation_id,
        idempotency_key=idempotency_key,
        audio=raw,
        text_=text,
        stt_source=stt_source,
        answer_option_id=answer_option_id,
        scan_id=scan_id,
    )
    if not created:
        return turn
    if not await _enqueue(container, turn["id"]):
        # no queue (JOBS_MODE=off) or Redis down: answer now rather than leave the turn queued
        await voice.process_turn(turn["id"])
        return await voice.get_turn(p, turn["id"])
    return turn


@router.get("/voice/turns/{turn_id}")
async def get_turn(turn_id: str, p: Farmer, voice: Voice) -> dict[str, Any]:
    return await voice.get_turn(p, turn_id)


async def _read_wav(audio: UploadFile | None, limit: int) -> bytes | None:
    """Type and size checks at the edge (415 / 413); `domain.audio` re-checks the full header."""
    if audio is None:
        return None
    if (audio.content_type or "").split(";")[0].strip().lower() not in WAV_TYPES:
        raise AppError(415, "unsupported_audio_type")
    raw = await audio.read(limit + 1)  # never read more than the limit + 1 byte
    if len(raw) > limit:
        raise AppError(413, "payload_too_large")
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise AppError(415, "unsupported_audio_type")  # a renamed MP3/WebM is not a WAV
    return raw


async def _enqueue(container: Any, turn_id: str) -> bool:
    if container.queue is None:
        return False
    try:
        await enqueue_voice_turn(container.queue, turn_id)
    except (RedisError, OSError) as exc:
        log.warning("voice_enqueue_failed", error_type=type(exc).__name__)
        return False
    return True


# --- help -----------------------------------------------------------------------------------------
@lru_cache
def load_help(path: Path = HELP_FILE) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


@router.get("/help/contacts")
async def help_contacts(
    p: Me, region: Annotated[str, Query(max_length=8)] = "BD-C"
) -> dict[str, Any]:
    """Only VERIFIED numbers are returned (plan.md D5); until then, office guidance only."""
    if region not in outbreak_rules.DIVISIONS:
        raise AppError(422, "region_invalid")
    data = load_help()
    contacts = [
        {k: c[k] for k in ("id", "kind", "phone", "name", "hours")}
        for c in data["contacts"]
        if c.get("verified") is True and (c["regions"] == "all" or region in c["regions"])
    ]
    return {"region_code": region, "contacts": contacts, "guidance": data["guidance"]}
