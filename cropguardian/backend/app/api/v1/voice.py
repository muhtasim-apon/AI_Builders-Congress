"""Voice agent endpoints (phase 13, DECISIONS D-044).

Contract: docs/plans/phase-13-voice-api-contract.md

GET    /api/v1/voice/status                       feature mode + limits (always answers)
POST   /api/v1/voice/conversations                start (optional scan_id = "ask about this result")
GET    /api/v1/voice/conversations                the farmer's own, newest first
GET    /api/v1/voice/conversations/{id}           one, with its turns
DELETE /api/v1/voice/conversations/{id}           delete it and all its turns
POST   /api/v1/voice/conversations/{id}/turns     multipart audio, text or answer (+ image)
GET    /api/v1/voice/turns/{id}                   poll every 2 s
GET    /api/v1/voice/turns/{id}/events            the same view as Server-Sent Events (D-054)
POST   /api/v1/voice/turns/{id}/feedback          was the advice helpful? (D-054)
GET    /api/v1/help/contacts?region=BD-X          office guidance (+ a call centre once verified)

Farmers only (real or demo). Another farmer's id answers 404, never 403. VOICE_MODE=off makes
every endpoint but /status answer 404.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api import deps
from app.api.v1.scans import FeedbackIn, Me, feedback_of
from app.core import sse
from app.core.authz import Principal, Resource, authorize
from app.core.errors import AppError
from app.services.scans import looks_like_image
from app.services.voice_agent import VoiceAgent

router = APIRouter(prefix="/api/v1", dependencies=deps.COMMON_DEPS, tags=["voice"])


async def farmer_dep(p: Me) -> Principal:
    """Deny-first: staff get 403 before any multipart body is parsed or read."""
    authorize(p, "voice:use", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
    return p


Farmer = Annotated[Principal, Depends(farmer_dep)]


def voice_of(container: deps.Ctn) -> VoiceAgent:
    if container.voice is None:
        raise AppError(503, "service_unavailable")
    return container.voice


class ConversationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    region_code: str = Field(pattern=r"^BD-[A-H]$")
    scan_id: str | None = Field(default=None, max_length=36)


@router.get("/voice/status")
async def voice_status(p: Farmer, container: deps.Ctn) -> dict[str, Any]:
    agent = voice_of(container)
    granted = await agent.consent_granted(p)
    return agent.status(p, granted)


@router.post("/voice/conversations", status_code=201)
async def create_conversation(
    body: ConversationIn, p: Farmer, container: deps.Ctn
) -> dict[str, Any]:
    await container.limiter.enforce("voice_conversation", p.user_id)
    return await voice_of(container).create_conversation(
        p, region_code=body.region_code, scan_id=body.scan_id
    )


@router.get("/voice/conversations")
async def list_conversations(p: Farmer, container: deps.Ctn) -> dict[str, Any]:
    return {"conversations": await voice_of(container).list_conversations(p)}


@router.get("/voice/conversations/{conversation_id}")
async def get_conversation(conversation_id: str, p: Farmer, container: deps.Ctn) -> dict[str, Any]:
    return await voice_of(container).get_conversation(p, conversation_id)


@router.delete("/voice/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, p: Farmer, container: deps.Ctn) -> Response:
    await voice_of(container).delete_conversation(p, conversation_id)
    return Response(status_code=204)


async def _read_capped(upload: UploadFile | None, limit: int, too_big: str) -> bytes | None:
    if upload is None:
        return None
    raw = await upload.read(limit + 1)  # never read more than the limit + 1 byte
    if len(raw) > limit:
        raise AppError(413, too_big)
    return raw or None


@router.post("/voice/conversations/{conversation_id}/turns", status_code=202)
async def add_turn(
    conversation_id: str,
    p: Farmer,
    container: deps.Ctn,
    ctx: deps.Ctx,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", max_length=80)],
    audio: Annotated[list[UploadFile] | None, File()] = None,  # one piece per <= 28 s
    image: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str | None, Form(max_length=2000)] = None,
    answer_option_id: Annotated[str | None, Form(max_length=80)] = None,
) -> dict[str, Any]:
    agent = voice_of(container)
    agent.ensure_enabled(p)  # VOICE_MODE=off answers 404 before any upload is checked or kept
    if not await agent.turn_exists(p, idempotency_key):  # a retry of a sent turn costs nothing
        await container.limiter.enforce("voice_turn", p.user_id)
    settings = container.settings
    pieces = audio or []
    if len(pieces) > agent.max_segments:
        raise AppError(413, "audio_too_large")  # longer than VOICE_MAX_SECONDS
    audio_parts: list[tuple[bytes, str]] = []
    for piece in pieces:
        data = await _read_capped(piece, settings.voice_max_audio_bytes, "audio_too_large")
        if data is not None:
            audio_parts.append((data, agent.audio_type(data)))
    image_bytes = await _read_capped(
        image, settings.max_upload_mb * 1024 * 1024, "payload_too_large"
    )
    if image_bytes is not None and not looks_like_image(image_bytes):
        raise AppError(415, "unsupported_image_type")
    reply, created = await agent.add_turn(
        p, conversation_id, idempotency_key=idempotency_key, request_id=ctx.request_id,
        audio_parts=audio_parts, text_in=text,
        answer_option_id=answer_option_id, image=image_bytes,
    )  # fmt: skip
    if not created:
        response.status_code = 200
    return reply


@router.get("/voice/turns/{turn_id}")
async def get_turn(turn_id: str, p: Farmer, container: deps.Ctn) -> dict[str, Any]:
    return await voice_of(container).get_turn(p, turn_id)


@router.post("/voice/turns/{turn_id}/feedback")
async def turn_feedback(
    turn_id: str, body: FeedbackIn, p: Farmer, container: deps.Ctn
) -> dict[str, Any]:
    voice_of(container).ensure_enabled(p)  # VOICE_MODE=off -> 404 like every other voice route
    await container.limiter.enforce("feedback", p.user_id)
    return await feedback_of(container).give(
        p, "turn", turn_id, helpful=body.helpful, reason=body.reason
    )


FINAL_TURN_STATES = frozenset({"done", "failed"})


@router.get(
    "/voice/turns/{turn_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def turn_events(
    turn_id: str, request: Request, p: Farmer, container: deps.Ctn
) -> StreamingResponse:
    """Live status of one turn. Same checks as the polling endpoint (another farmer's id -> 404),
    checked before the stream opens; at most 3 streams per farmer; ends after 90 s."""
    if not sse.origin_ok(request.headers.get("origin"), deps.allowed_origins(container.settings)):
        raise AppError(403, "origin_not_allowed")
    agent = voice_of(container)
    await agent.get_turn(p, turn_id)  # 404 before any stream or slot
    key = await sse.acquire_slot(container.redis, p.user_id)
    redis = container.redis

    async def fetch() -> dict[str, Any]:
        return await agent.get_turn(p, turn_id)

    async def body() -> Any:
        try:
            async for frame in sse.poll_stream(
                fetch, lambda view: view.get("status") in FINAL_TURN_STATES
            ):
                if await request.is_disconnected():
                    return
                yield frame
        finally:
            if redis is not None:
                await sse.release_slot(redis, key)

    return StreamingResponse(body(), media_type="text/event-stream", headers=sse.HEADERS)


@router.get("/help/contacts")
async def help_contacts(
    p: Farmer, container: deps.Ctn, region: Annotated[str, Query(max_length=8)]
) -> dict[str, Any]:
    return voice_of(container).help_contacts(p, region)
