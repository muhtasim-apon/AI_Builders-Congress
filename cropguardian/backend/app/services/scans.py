"""Scan -> diagnosis -> cited advice, and human-approved outbreak alerts (Gantt P2 + P3).

Pipeline for POST /api/v1/scans:
  1. validate + harden the upload (size, magic bytes, decode, decompression-bomb guard, EXIF/GPS
     strip by re-encoding to JPEG, SHA-256 of the re-encoded bytes);
  2. cheap local photo-quality check; a poor photo abstains WITHOUT calling the model;
  3. Llama vision -> JSON -> `domain.decision.decide` (abstain below threshold, rice only);
  4. diagnosed -> `domain.kb_search.search` (<= 8 BRRI chunks) -> Llama Bangla advice ->
     `domain.advice_validator.validate`; one retry, then the static card built verbatim from chunks;
  5. store the row (no image bytes: D-032) and refresh the outbreak draft for that disease+division.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.authz import Principal, Resource, authorize
from app.core.clock import utcnow
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.tenancy import db_context_for
from app.db.session import session_scope, system_scope
from app.domain import (
    advice_validator,
    alert_templates,
    decision,
    fallback_cards,
    kb_search,
    outbreak_rules,
    validator_rules,
)
from app.ml.leaf_classifier import LeafClassifier
from app.rag.retriever import Retrieval, Retriever
from app.services import events
from app.services.advice_cache import ADVICE_TOTAL, AdviceCache, cache_key
from app.services.kb_admin import tables_missing
from app.services.llm import (
    ADVICE_PROMPT_VERSION,
    ADVICE_QUESTION_PROMPT_VERSION,
    ADVICE_V3_PROMPT_VERSION,
    VISION_PROMPT_VERSION,
    LlamaService,
    LlmUnavailableError,
)
from app.services.weather import WeatherService

KB_FILE = Path(__file__).resolve().parent.parent / "data" / "kb_brri_rice.json"
MAX_PIXELS = 40_000_000  # decompression-bomb guard
MAX_SIDE = 1024  # re-encoded size sent to the model
MIN_SIDE = 200
_IDEM = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")
log = get_logger("cg.scans")

SAFETY_BN = (
    "কোনো রাসায়নিক ব্যবহারের আগে আপনার উপজেলা কৃষি অফিস বা উপসহকারী কৃষি কর্মকর্তার সাথে কথা বলুন। "
    "এই পরামর্শ এখনো কোনো কৃষিবিদ পর্যালোচনা করেননি।"
)


# ------------------------------------------------------------------------------------------------
# knowledge base
@dataclass(frozen=True)
class KnowledgeBase:
    version: str
    chunks: tuple[kb_search.Chunk, ...]
    sources: dict[str, dict[str, Any]]
    diseases: dict[str, dict[str, str]]
    excluded: tuple[dict[str, Any], ...]
    transcription: str
    policy: str

    @property
    def disease_codes(self) -> frozenset[str]:
        return frozenset(self.diseases)

    def by_id(self) -> dict[str, kb_search.Chunk]:
        return {c.id: c for c in self.chunks}


@lru_cache
def load_kb(path: Path = KB_FILE) -> KnowledgeBase:
    raw = json.loads(path.read_text(encoding="utf-8"))
    chunks = tuple(kb_search.parse_chunks(raw["chunks"]))
    sources = raw["sources"]
    diseases = raw["diseases"]
    for chunk in chunks:
        if chunk.source_id not in sources or chunk.disease not in diseases:
            raise ValueError(f"chunk {chunk.id} references an unknown source or disease")
    return KnowledgeBase(
        version=raw["version"],
        chunks=chunks,
        sources=sources,
        diseases=diseases,
        excluded=tuple(raw.get("excluded", [])),
        transcription=raw["transcription"],
        policy=raw["policy"],
    )


def excerpt(text_: str, words: int = 50) -> str:
    parts = text_.split()
    return " ".join(parts[:words]) + (" …" if len(parts) > words else "")


# ------------------------------------------------------------------------------------------------
# image hardening
@dataclass(frozen=True)
class ProcessedImage:
    jpeg: bytes
    sha256: str
    quality_issue: str | None


def looks_like_image(raw: bytes) -> bool:
    """JPEG, PNG or WebP by the file's first bytes (the client's label is not trusted)."""
    is_webp = raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return is_webp or any(raw.startswith(m) for m in _MAGIC)


def process_image(raw: bytes, max_bytes: int) -> ProcessedImage:
    if not raw:
        raise AppError(422, "image_missing")
    if len(raw) > max_bytes:
        raise AppError(413, "payload_too_large")
    if not looks_like_image(raw):
        raise AppError(415, "unsupported_image_type")
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in ("JPEG", "PNG", "WEBP"):
                raise AppError(415, "unsupported_image_type")
            probe.verify()
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            oriented = ImageOps.exif_transpose(img) or img
            rgb = oriented.convert("RGB")
    except AppError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        raise AppError(422, "image_unreadable") from exc
    width, height = rgb.size
    issue = None if min(width, height) >= MIN_SIDE else "too_small"
    rgb.thumbnail((MAX_SIDE, MAX_SIDE))
    if issue is None:
        issue = _quality_issue(rgb)
    out = io.BytesIO()
    rgb.save(out, format="JPEG", quality=85, optimize=True)  # no exif= => metadata dropped
    jpeg = out.getvalue()
    return ProcessedImage(jpeg=jpeg, sha256=hashlib.sha256(jpeg).hexdigest(), quality_issue=issue)


def _quality_issue(rgb: Image.Image) -> str | None:
    """Heuristic thresholds (not tuned on data): very dark, very bright, or almost no edges."""
    gray = rgb.convert("L")
    small = gray.copy()
    small.thumbnail((256, 256))
    mean = ImageStat.Stat(small).mean[0]
    if mean < 25:
        return "too_dark"
    if mean > 235:
        return "too_bright"
    edge_img = small.filter(ImageFilter.FIND_EDGES)
    w, h = edge_img.size
    edge_img = edge_img.crop((2, 2, max(3, w - 2), max(3, h - 2)))  # the filter fires on borders
    edges = ImageStat.Stat(edge_img).stddev[0]
    if edges < 6:
        return "blurry"
    return None


def triage_record(data: Any) -> dict[str, Any] | None:
    """The model's raw answer, size-capped, for audit and threshold tuning. Never shown to farmers
    (the view strips it); contains no personal data (the model only ever saw the leaf photo)."""
    if not isinstance(data, dict):
        return {"parse": "invalid"}
    out: dict[str, Any] = {}
    for key in ("crop", "disease", "image_quality", "reasoning_short"):
        value = data.get(key)
        if isinstance(value, str):
            out[key] = value[:200]
    conf = data.get("confidence")
    if isinstance(conf, int | float) and not isinstance(conf, bool):
        out["confidence"] = round(float(conf), 3)
    return out


# ------------------------------------------------------------------------------------------------
# service
K_ANON = 5


def _k_anon(count: int) -> int | str:
    """0 stays 0 (nothing to hide); 1..K_ANON-1 becomes "<5"; K_ANON and above is rounded DOWN to
    a multiple of K_ANON. Rounding every cell and the total the same way keeps them consistent and
    stops a hidden small cell being worked out by subtracting exact cells from the total."""
    if count == 0:
        return 0
    return count // K_ANON * K_ANON if count >= K_ANON else f"<{K_ANON}"


def _public_weather(raw: Any) -> dict[str, Any] | None:
    """Only the summary numbers and reasons; None when no forecast was available."""
    if not isinstance(raw, dict) or raw.get("source") is None:
        return None
    keys = ("humidity_mean", "rain_mm", "temp_min", "temp_max", "reasons", "source", "rule")
    return {k: raw.get(k) for k in keys}


class ScanService:
    def __init__(self, engine: AsyncEngine, llm: LlamaService, max_upload_mb: int) -> None:
        self.engine = engine
        self.llm = llm
        self.max_bytes = max_upload_mb * 1024 * 1024
        self.kb = load_kb()
        self.weather: WeatherService | None = None  # set by the container (D-055)
        self.retriever: Retriever | None = None  # set when RETRIEVER=hybrid (D-060)
        self.cache: AdviceCache | None = None  # set by the container when Redis exists (D-062)
        self.advice_v3 = False  # ADVICE_FORMAT=v3 (D-062)
        self.classifier: LeafClassifier | None = None  # LEAF_CLASSIFIER_MODE=shadow (D-066)

    # -- views ---------------------------------------------------------------------------------
    def _citation_view(self, chunk_id: str) -> dict[str, Any] | None:
        chunk = self.kb.by_id().get(chunk_id)
        if chunk is None:
            return None
        src = self.kb.sources[chunk.source_id]
        return {
            "id": chunk.id,
            "source_id": chunk.source_id,
            "title": src["title"],
            "publisher": src["publisher"],
            "url": src["url"],
            "page": chunk.page,
            "excerpt": excerpt(chunk.text),
        }

    def view(self, row: dict[str, Any]) -> dict[str, Any]:
        disease = row.get("disease")
        names = self.kb.diseases.get(disease or "", {})
        cites = [c for c in (self._citation_view(i) for i in row.get("citations") or []) if c]
        advice = {k: v for k, v in (row.get("advice") or {}).items() if k != "triage"}
        return {
            "id": str(row["id"]),
            "created_at": row["created_at"].isoformat(),
            "status": row["status"],
            "crop": row.get("crop"),
            "disease": disease,
            "disease_bn": names.get("bn"),
            "disease_en": names.get("en"),
            "confidence_band": row.get("confidence_band"),
            "reason": row.get("reason"),
            "region_code": row["region_code"],
            "advice": advice or None,
            "advice_source": row.get("advice_source", "none"),
            "citations": cites,
            "model": row.get("model"),
            "prompt_version": row.get("prompt_version"),
            "latency_ms": row.get("latency_ms"),
            "kb_version": self.kb.version,
            "reviewed_by_agronomist": False,
            "synthetic": bool(row.get("synthetic")),
        }

    # -- advice --------------------------------------------------------------------------------
    def static_card(
        self, disease: str, hits: list[kb_search.Hit], *, from_photo: bool = True
    ) -> dict[str, Any]:
        """Verbatim BRRI text, so it can never contain an invented number or chemical.
        `from_photo=False` (voice advice from words or answers only) must not claim a photo."""
        return fallback_cards.disease_card(
            self.kb.diseases[disease]["bn"],
            [h.chunk for h in hits],
            SAFETY_BN,
            from_photo=from_photo,
        )

    def healthy_card(self) -> dict[str, Any]:
        """Cited general-care steps for a healthy leaf (CC-07)."""
        return fallback_cards.general_card(
            fallback_cards.HEALTHY_SUMMARY, self.kb.by_id(), SAFETY_BN
        )

    def citations_view(self, chunk_ids: list[str]) -> list[dict[str, Any]]:
        """Resolved citations for ids (unknown ids are dropped)."""
        return [c for c in (self._citation_view(i) for i in chunk_ids) if c]

    async def retrieve(self, disease: str, question: str | None = None) -> list[kb_search.Hit]:
        """Up to 8 chunks for a disease; [] means no advice may be written.

        With the hybrid retriever, a failed gate is a real answer (no usable passage, e.g. the
        document was retired) and is returned as []. Errors fail closed the same way; only a
        database without the kb tables (0007 not applied, so nothing can be retired) uses the
        bundled search."""
        if self.retriever is not None:
            names = self.kb.diseases[disease]
            try:
                found = await self.retriever.retrieve(
                    disease=disease,
                    disease_bn=names["bn"],
                    disease_en=names["en"],
                    question=question or "",
                )
            except Exception as exc:  # type only: messages may carry SQL parameters
                missing = tables_missing(exc)
                log.warning("retriever_degraded", error=type(exc).__name__, legacy=missing)
                if not missing:
                    return []
            else:
                if not found.gate.passed:
                    await self._record_gap(disease, found)
                    return []
                by_id = self.kb.by_id()
                hits = [
                    kb_search.Hit(by_id[cid], 1.0 / rank)
                    for rank, cid in enumerate(found.ids, start=1)
                    if cid in by_id
                ]
                if len(hits) != len(found.ids):  # the database and the bundled KB have diverged
                    log.warning("kb_drift", unknown=len(found.ids) - len(hits))
                return hits
        return kb_search.search(self.kb.chunks, disease=disease, k=kb_search.MAX_K)

    async def _record_gap(self, disease: str, found: Retrieval) -> None:
        """`kb.gap` audit event (spec 10.4): disease code and counts, never the question."""
        log.info("kb_gap", disease=disease, support=found.gate.disease_support)
        try:
            async with system_scope(self.engine) as db:
                await events.record(
                    db,
                    action="kb.gap",
                    actor_role="system",
                    object_type="disease",
                    object_id=disease,
                    after={"mode": found.mode, "support": found.gate.disease_support},
                )
        except Exception as exc:  # losing the event must not lose the farmer's result
            log.warning("kb_gap_not_recorded", error=type(exc).__name__)

    async def make_advice(
        self, disease: str, question: str | None = None, *, from_photo: bool = True
    ) -> tuple[dict[str, Any], list[str], str]:
        """Validated advice for a disease. `question` (voice agent, already scrubbed) only lets the
        farmer's words order the steps; scans call this without it (behaviour unchanged)."""
        hits = await self.retrieve(disease, question)
        if not hits:
            ADVICE_TOTAL.labels("none").inc()
            return {}, [], "none"
        retrieved = {h.chunk.id: h.chunk.text for h in hits}
        # the model sees the situating context first, then the verbatim passage (contextual RAG)
        sources = [(h.chunk.id, h.chunk.indexed) for h in hits]
        written = await self._written_advice(disease, question, sources, retrieved)
        if written is not None:
            return written, list(written["citations"]), "llm"
        card = self._checked_card(disease, hits, retrieved, from_photo=from_photo)
        ADVICE_TOTAL.labels("static_card").inc()
        return card, list(card["citations"]), "static_card"

    def prompt_version(self, question: str | None = None) -> str:
        """The advice prompt in use, stored with every model-written answer."""
        if self.advice_v3:
            return ADVICE_V3_PROMPT_VERSION
        return ADVICE_QUESTION_PROMPT_VERSION if question else ADVICE_PROMPT_VERSION

    def _accept(
        self, data: Any, disease: str, retrieved: dict[str, str]
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """(advice to show, []) or (None, failed rules). The safety line is never model-written."""
        if self.advice_v3:
            names = list(self.kb.diseases[disease].values())
            errors = validator_rules.check(data, retrieved, names)
            return (None, errors) if errors else (validator_rules.to_view(data, SAFETY_BN), [])
        errors = advice_validator.validate(data, retrieved)
        return (None, errors) if errors else ({**data, "safety_bn": SAFETY_BN}, [])

    async def _written_advice(
        self,
        disease: str,
        question: str | None,
        sources: list[tuple[str, str]],
        retrieved: dict[str, str],
    ) -> dict[str, Any] | None:
        """Cached or model-written advice that passed every rule; None = show the card."""
        key = ""
        if self.cache is not None and not question:
            key = cache_key(disease, self.prompt_version(), self.llm.models, sources)
            cached, _ = self._accept(await self.cache.get(key), disease, retrieved)
            await self.cache.count(hit=cached is not None)
            if cached is not None:
                log.info("advice_cached", disease=disease)
                ADVICE_TOTAL.labels("cached").inc()
                return cached
        rejected: dict[str, str] = {}
        for _attempt in range(2):  # first try + one retry that says which rules failed
            try:
                reply = await self.llm.advice(
                    self.kb.diseases[disease]["bn"], sources, question=question, **rejected
                )
            except LlmUnavailableError:
                return None
            advice, errors = self._accept(reply.data, disease, retrieved)
            if advice is not None and reply.data is not None:
                if key and self.cache is not None:
                    await self.cache.put(key, reply.data)
                ADVICE_TOTAL.labels("llm").inc()
                return advice
            log.info("advice_rejected", disease=disease, errors=errors)
            await self._record_rejection(disease, errors)
            rejected = {"rejected": validator_rules.feedback(errors)}
        return None

    async def _record_rejection(self, disease: str, errors: list[str]) -> None:
        """`advice.rejected` audit event (spec 10.8, CC-17): rule codes only, never the text."""
        if self.engine is None:  # offline evals have no database
            return
        try:
            async with system_scope(self.engine) as db:
                await events.record(
                    db,
                    action="advice.rejected",
                    actor_role="system",
                    object_type="disease",
                    object_id=disease,
                    after={"rules": errors, "prompt": self.prompt_version()},
                )
        except Exception as exc:  # losing the event must not lose the farmer's result
            log.warning("advice_rejection_not_recorded", error=type(exc).__name__)

    def _checked_card(
        self,
        disease: str,
        hits: list[kb_search.Hit],
        retrieved: dict[str, str],
        *,
        from_photo: bool,
    ) -> dict[str, Any]:
        """The verbatim card, checked like a model answer. A card copies passages, so a poisoned
        passage would otherwise reach the farmer without any model being involved (LLM04)."""
        card = self.static_card(disease, hits, from_photo=from_photo)
        if not advice_validator.validate(card, retrieved):
            return card
        log.error("static_card_rejected", disease=disease)
        return self.static_card(disease, hits[:0], from_photo=from_photo)  # "contact the office"

    async def _advice_for(self, result: decision.Decision) -> tuple[dict[str, Any], list[str], str]:
        if result.status == "diagnosed" and result.disease:
            return await self.make_advice(result.disease)
        if result.status == "healthy":
            card = self.healthy_card()
            return card, list(card["citations"]), "static_card"
        return {}, [], "none"

    # -- create --------------------------------------------------------------------------------
    async def create(
        self,
        p: Principal,
        *,
        image: bytes,
        region_code: str,
        idempotency_key: str,
        request_id: str,
    ) -> dict[str, Any]:
        authorize(p, "scans:create", Resource(owner_id=p.user_id, tenant_id=p.tenant_id))
        if region_code not in outbreak_rules.DIVISIONS:
            raise AppError(422, "region_invalid")
        if not _IDEM.match(idempotency_key or ""):
            raise AppError(422, "idempotency_key_invalid")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)

        existing = await self._find(ctx, p.user_id, idempotency_key)
        if existing is not None:
            return self.view(existing)

        processed = process_image(image, self.max_bytes)
        started = utcnow()
        model: str | None = None
        crop: str | None = None
        triage: dict[str, Any] | None = None
        if processed.quality_issue is not None:
            result = decision.Decision(status="not_sure", reason="poor_image")
        else:
            try:
                reply = await self.llm.vision(processed.jpeg)
                model = reply.model
                triage = triage_record(reply.data)
                result = decision.decide(reply.data, self.kb.disease_codes)
            except LlmUnavailableError as exc:
                # reason codes only (http_401, not_configured, daily_cap, ...): never a secret
                model = f"unavailable:{exc.reason}"[:120]
                result = decision.Decision(status="not_sure", reason="model_error")
        crop = result.crop
        triage = await self._with_shadow(triage, processed)

        advice, citations, advice_source = await self._advice_for(result)
        latency_ms = int((utcnow() - started).total_seconds() * 1000)
        if triage is not None:  # audit trail of what the model actually said (staff-visible only)
            advice = {**advice, "triage": triage}

        row = {
            "tenant": p.tenant_id,
            "uid": p.user_id,
            "idem": idempotency_key,
            "sha": processed.sha256,
            "region": region_code,
            "status": result.status,
            "crop": crop,
            "disease": result.disease,
            "band": result.band,
            "reason": result.reason,
            "advice": json.dumps(advice, ensure_ascii=False),
            "citations": citations,
            "src": advice_source,
            "model": model,
            "pv": (
                f"{VISION_PROMPT_VERSION}+{self.prompt_version()}"
                if advice_source == "llm"
                else VISION_PROMPT_VERSION
            ),
            "lat": latency_ms,
            "synthetic": p.is_demo,
        }
        async with session_scope(self.engine, ctx) as db:
            inserted = (
                (
                    await db.execute(
                        text(
                            "INSERT INTO scans (tenant_id, user_id, idempotency_key, image_sha256, "
                            "region_code, status, crop, disease, confidence_band, reason, advice, "
                            "citations, advice_source, model, prompt_version, latency_ms, "
                            "synthetic) "
                            "VALUES (:tenant, CAST(:uid AS uuid), :idem, :sha, :region, :status, "
                            ":crop, :disease, :band, :reason, CAST(:advice AS jsonb), :citations, "
                            ":src, :model, :pv, :lat, :synthetic) "
                            "ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING *"
                        ),
                        row,
                    )
                )
                .mappings()
                .first()
            )
        if inserted is None:  # a concurrent duplicate won the race
            again = await self._find(ctx, p.user_id, idempotency_key)
            if again is None:
                raise AppError(409, "conflict")
            return self.view(again)
        if result.status == "diagnosed" and result.disease:
            try:
                await self.refresh_outbreak(p.tenant_id, result.disease, region_code)
            except Exception as exc:  # an alert failure must not lose the farmer's result
                log.warning("outbreak_refresh_failed", error_type=type(exc).__name__)
        log.info(
            "scan_created",
            request_id=request_id,
            status=result.status,
            reason=result.reason,
            advice_source=advice_source,
            latency_ms=latency_ms,
        )
        return self.view(dict(inserted))

    async def _with_shadow(
        self, triage: dict[str, Any] | None, processed: ProcessedImage
    ) -> dict[str, Any] | None:
        """Add the local classifier's guess to the staff-only triage record (never shown to
        farmers). Poor photos are not classified: the farmer was already told to retake them."""
        if processed.quality_issue is not None:
            return triage
        local = await self._shadow_opinion(processed.jpeg)
        return triage if local is None else {**(triage or {}), "local": local}

    async def _shadow_opinion(self, jpeg: bytes) -> dict[str, Any] | None:
        """The local classifier's guess (D-066), or None. Bounded by a 4 s timeout; any failure is
        logged by type only and never affects the scan."""
        if self.classifier is None:
            return None
        try:
            opinion = await asyncio.wait_for(asyncio.to_thread(self.classifier.predict, jpeg), 4.0)
        except Exception as exc:
            log.warning("leaf_classifier_failed", error_type=type(exc).__name__)
            return None
        return opinion.record()

    async def _find(self, ctx: Any, user_id: str, idem: str) -> dict[str, Any] | None:
        async with session_scope(self.engine, ctx) as db:
            found = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM scans WHERE user_id = CAST(:u AS uuid) "
                            "AND idempotency_key = :k"
                        ),
                        {"u": user_id, "k": idem},
                    )
                )
                .mappings()
                .first()
            )
        return dict(found) if found else None

    async def list_mine(self, p: Principal, limit: int = 30) -> list[dict[str, Any]]:
        authorize(p, "scans:read")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            rows = (
                (
                    await db.execute(
                        text(
                            "SELECT * FROM scans WHERE user_id = CAST(:u AS uuid) "
                            "ORDER BY created_at DESC LIMIT :n"
                        ),
                        {"u": p.user_id, "n": max(1, min(limit, 100))},
                    )
                )
                .mappings()
                .all()
            )
        return [self.view(dict(r)) for r in rows]

    async def get(self, p: Principal, scan_id: str) -> dict[str, Any]:
        authorize(p, "scans:read")
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", scan_id):
            raise AppError(404, "not_found")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text("SELECT * FROM scans WHERE id = CAST(:i AS uuid)"), {"i": scan_id}
                    )
                )
                .mappings()
                .first()
            )
            # the caller's own answer only: reviewers may read every row of their tenant (RLS)
            mine = (
                await db.execute(
                    text(
                        "SELECT helpful FROM advice_feedback WHERE scan_id = CAST(:i AS uuid) "
                        "AND user_id = CAST(:u AS uuid)"
                    ),
                    {"i": scan_id, "u": p.user_id},
                )
            ).scalar_one_or_none()
        if row is None:  # RLS hides other users' rows: indistinguishable from missing
            raise AppError(404, "not_found")
        return {**self.view(dict(row)), "my_feedback": mine}

    async def stats(self, p: Principal, days: int = 30) -> dict[str, Any]:
        """Scan counts per division and outcome for the reviewer chart. Counts only: no user ids,
        no advice text. RLS limits staff to their own tenant (demo staff see demo scans)."""
        authorize(p, "scans:stats")
        days = max(1, min(days, 90))
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            rows = (
                await db.execute(
                    text(
                        "SELECT region_code, status, count(*) FROM scans "
                        "WHERE created_at >= :since GROUP BY region_code, status"
                    ),
                    {"since": utcnow() - timedelta(days=days)},
                )
            ).all()
        by_region: dict[str, dict[str, Any]] = {
            code: {
                "region_code": code,
                "region_bn": bn,
                "region_en": en,
                "diagnosed": 0,
                "not_sure": 0,
                "healthy": 0,
            }
            for code, (bn, en) in outbreak_rules.DIVISIONS.items()
        }
        for region, status, count in rows:
            if region in by_region and status in ("diagnosed", "not_sure", "healthy"):
                by_region[region][status] = int(count)
        return {"days": days, "divisions": list(by_region.values())}

    async def map_summary(self, p: Principal, days: int = 7) -> dict[str, Any]:
        """Diagnosed scans per division and disease for the outbreak map (spec FR-OUT-5, D-055).

        Counts of the caller's own tenant only, never a user, a scan or a location below the
        division. k-anonymity: any count below K_ANON is returned as the string "<5", and so is a
        division total below it, so a single farmer's scan can never be singled out; larger counts
        and totals are rounded down to a multiple of K_ANON so cells and totals stay consistent."""
        authorize(p, "map:read")
        if days not in (7, 30):
            raise AppError(422, "days_invalid")
        async with system_scope(self.engine) as db:
            rows = (
                await db.execute(
                    text(
                        "SELECT region_code, disease, count(*) FROM scans WHERE tenant_id = :t "
                        "AND status = 'diagnosed' AND created_at >= :since "
                        "GROUP BY region_code, disease"
                    ),
                    {"t": p.tenant_id, "since": utcnow() - timedelta(days=days)},
                )
            ).all()
        counts: dict[str, dict[str, int]] = {code: {} for code in outbreak_rules.DIVISIONS}
        for region, disease, count in rows:
            if region in counts and disease in self.kb.diseases:
                counts[region][disease] = int(count)
        divisions = []
        for code, (bn, en) in outbreak_rules.DIVISIONS.items():
            total = sum(counts[code].values())
            divisions.append(
                {
                    "region_code": code,
                    "region_bn": bn,
                    "region_en": en,
                    # rounded down to 5s, so total minus the shown cells cannot reveal a hidden one
                    "total": _k_anon(total),
                    "diseases": {d: _k_anon(n) for d, n in sorted(counts[code].items())},
                }
            )
        return {
            "days": days,
            "k": K_ANON,
            "rounded_down_to": K_ANON,
            "divisions": divisions,
            "synthetic": p.tenant_id == "demo",
            "note": "Counts of photos diagnosed by the app; not confirmed cases.",
        }

    # -- outbreaks -----------------------------------------------------------------------------
    async def refresh_outbreak(self, tenant: str, disease: str, region: str) -> list[str]:
        """Create or update the ONE open draft for (tenant, disease, division) when the rule fires.
        The draft carries a weather band (Open-Meteo, cached; unknown if unavailable) and fixed-
        template text checked by `alert_templates.validate_alert_text` (D-055). Returns the ids of
        drafts created or updated. Weather is fetched outside any transaction."""
        now = utcnow()
        async with system_scope(self.engine) as db:
            rows = (
                await db.execute(
                    text(
                        # real farmers count once each (D-067); the demo account is shared by
                        # every visitor, so there each photo stands for a different person
                        "SELECT disease, region_code, created_at, CASE WHEN tenant_id = 'demo' "
                        "THEN id::text ELSE user_id::text END FROM scans WHERE tenant_id = :t "
                        "AND disease = :d AND region_code = :r AND status = 'diagnosed' "
                        "AND created_at >= :since"
                    ),
                    {"t": tenant, "d": disease, "r": region, "since": now - outbreak_rules.WINDOW},
                )
            ).all()
            approved = (
                await db.execute(
                    text(
                        "SELECT case_count FROM outbreak_alerts WHERE tenant_id = :t "
                        "AND disease = :d AND region_code = :r AND status = 'approved' "
                        "AND window_end >= :since ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"t": tenant, "d": disease, "r": region, "since": now - outbreak_rules.WINDOW},
                )
            ).scalar_one_or_none()
        found = [
            c
            for c in outbreak_rules.clusters(
                (outbreak_rules.Case(r[0], r[1], r[2], r[3]) for r in rows), now
            )
            if outbreak_rules.needs_new_draft(c.count, approved)
        ]
        if not found:
            return []
        weather = await self.weather.for_division(region) if self.weather is not None else None
        risk = outbreak_rules.risk_band(weather)
        ids: list[str] = []
        async with system_scope(self.engine) as db:
            for cluster in found:
                message_bn, message_en = self._alert_text(cluster, risk.band)
                row = await db.execute(
                    text(
                        "INSERT INTO outbreak_alerts (tenant_id, disease, region_code, case_count, "
                        "window_start, window_end, synthetic, risk_band, weather, message_bn, "
                        "message_en) VALUES (:t, :d, :r, :n, :a, :b, :s, :rb, "
                        "CAST(:w AS jsonb), :mbn, :men) "
                        "ON CONFLICT (tenant_id, disease, region_code) WHERE status = 'draft' "
                        "DO UPDATE SET case_count = EXCLUDED.case_count, "
                        "window_start = EXCLUDED.window_start, window_end = EXCLUDED.window_end, "
                        "risk_band = EXCLUDED.risk_band, weather = EXCLUDED.weather, "
                        "message_bn = EXCLUDED.message_bn, message_en = EXCLUDED.message_en "
                        "RETURNING id"
                    ),
                    {
                        "t": tenant,
                        "d": cluster.disease,
                        "r": cluster.region_code,
                        "n": cluster.count,
                        "a": cluster.first,
                        "b": cluster.last,
                        "s": tenant == "demo",
                        "rb": risk.band,
                        "w": json.dumps(
                            {
                                **(weather.__dict__ if weather else {}),
                                "reasons": list(risk.reasons),
                                "source": "open-meteo" if weather else None,
                                "rule": outbreak_rules.RISK_RULE_LABEL,
                            }
                        ),
                        "mbn": message_bn,
                        "men": message_en,
                    },
                )
                ids.append(str(row.scalar_one()))
        return ids

    def _alert_text(
        self, cluster: outbreak_rules.Cluster, band: str
    ) -> tuple[str | None, str | None]:
        names = self.kb.diseases.get(cluster.disease)
        division = outbreak_rules.DIVISIONS.get(cluster.region_code)
        if names is None or division is None:
            return None, None
        facts = alert_templates.AlertFacts(
            disease_bn=names["bn"],
            disease_en=names["en"],
            division_bn=division[0],
            division_en=division[1],
            case_count=cluster.count,
            window_days=outbreak_rules.WINDOW.days,
            risk_band=band,
        )
        bn, en = alert_templates.render(facts)
        problems = alert_templates.validate_alert_text(
            bn, facts, lang="bn"
        ) + alert_templates.validate_alert_text(en, facts, lang="en")
        if problems:  # never store text that fails the checks; the screen builds its own label
            log.error("alert_text_rejected", problems=problems)
            return None, None
        return bn, en

    def alert_view(self, row: dict[str, Any]) -> dict[str, Any]:
        names = self.kb.diseases.get(row["disease"], {})
        division = outbreak_rules.DIVISIONS.get(row["region_code"], ("", ""))
        return {
            "id": str(row["id"]),
            "disease": row["disease"],
            "disease_bn": names.get("bn"),
            "disease_en": names.get("en"),
            "region_code": row["region_code"],
            "region_bn": division[0],
            "region_en": division[1],
            "case_count": row["case_count"],
            "window_start": row["window_start"].isoformat(),
            "window_end": row["window_end"].isoformat(),
            "status": row["status"],
            "decided_at": row["decided_at"].isoformat() if row.get("decided_at") else None,
            "created_at": row["created_at"].isoformat(),
            "unverified": True,
            "synthetic": bool(row.get("synthetic")),
            "risk_band": row.get("risk_band") or "unknown",
            "weather": _public_weather(row.get("weather")),
            "message_bn": row.get("message_bn"),
            "message_en": row.get("message_en"),
        }

    async def list_alerts(self, p: Principal) -> list[dict[str, Any]]:
        authorize(p, "alerts:read")
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        now = utcnow()
        if p.base == "farmer":  # farmers: the latest current alert per disease and division
            query = (
                "SELECT * FROM (SELECT DISTINCT ON (disease, region_code) * FROM outbreak_alerts "
                "WHERE status = 'approved' ORDER BY disease, region_code, created_at DESC) latest "
                "WHERE window_end >= :fresh ORDER BY created_at DESC LIMIT 50"
            )
        else:  # staff keep the history, drafts first
            query = (
                "SELECT * FROM outbreak_alerts WHERE created_at >= :since "
                "ORDER BY (status = 'draft') DESC, created_at DESC LIMIT 50"
            )
        async with session_scope(self.engine, ctx) as db:
            rows = (
                (
                    await db.execute(
                        text(query),
                        {
                            "since": now - timedelta(days=60),
                            "fresh": now - outbreak_rules.WINDOW,
                        },
                    )
                )
                .mappings()
                .all()
            )
        return [self.alert_view(dict(r)) for r in rows]

    async def decide_alert(
        self,
        p: Principal,
        alert_id: str,
        *,
        approve: bool,
        request_id: str,
        ip_hash: str,
    ) -> dict[str, Any]:
        authorize(p, "alerts:decide", Resource(tenant_id=p.tenant_id))
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", alert_id):
            raise AppError(404, "not_found")
        new_status = "approved" if approve else "rejected"
        ctx = db_context_for(p.user_id, p.role, p.region_codes)
        async with session_scope(self.engine, ctx) as db:
            row = (
                (
                    await db.execute(
                        text(
                            "UPDATE outbreak_alerts SET status = :s, "
                            "decided_by = CAST(:u AS uuid), "
                            "decided_at = now() WHERE id = CAST(:i AS uuid) AND status = 'draft' "
                            "RETURNING *"
                        ),
                        {"s": new_status, "u": p.user_id, "i": alert_id},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise AppError(409, "alert_not_draft")
            await events.record(
                db,
                action=f"alert.{new_status}",
                actor_id=p.user_id,
                actor_role=p.role,
                tenant_id=p.tenant_id,
                object_type="outbreak_alert",
                object_id=alert_id,
                request_id=request_id,
                ip_hash=ip_hash,
                before={"status": "draft"},
                after={"status": new_status},
            )
        return self.alert_view(dict(row))
