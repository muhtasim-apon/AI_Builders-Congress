"""Wires the identity services once per application (created in the lifespan)."""

from __future__ import annotations

from dataclasses import dataclass

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.captcha import Captcha
from app.core.config import Settings
from app.core.platform_settings import defaults
from app.core.ratelimit import RateLimiter
from app.core.redis import make_redis
from app.core.sessions import SessionStore
from app.ml.leaf_classifier import get_classifier
from app.rag.retriever import Retriever
from app.services.advice_cache import AdviceCache
from app.services.alert_notify import AlertNotifier
from app.services.auth import AuthService
from app.services.feedback import FeedbackService
from app.services.kb_admin import KbAdminService
from app.services.llm import LlamaService
from app.services.notify import Notifier
from app.services.scans import ScanService
from app.services.simulation import SimulationService
from app.services.stt import SttService
from app.services.users import UsersService
from app.services.voice_agent import VoiceAgent
from app.services.weather import WeatherService


@dataclass
class Container:
    settings: Settings
    engine: AsyncEngine
    redis: Redis | None
    sessions: SessionStore
    limiter: RateLimiter
    captcha: Captcha
    notifier: Notifier
    auth: AuthService
    users: UsersService
    llm: LlamaService | None = None
    scans: ScanService | None = None
    voice: VoiceAgent | None = None
    feedback: FeedbackService | None = None
    alerts: AlertNotifier | None = None
    simulation: SimulationService | None = None
    kb_admin: KbAdminService | None = None

    async def close(self) -> None:
        await self.notifier.aclose()
        if self.voice is not None:
            await self.voice.aclose()
            await self.voice.stt.aclose()
        if self.llm is not None:
            await self.llm.aclose()
        if self.scans is not None and self.scans.weather is not None:
            await self.scans.weather.aclose()
        if self.redis is not None:
            await self.redis.aclose()


def build_container(settings: Settings, engine: AsyncEngine) -> Container:
    redis = make_redis(settings)
    demo_minutes = int(defaults()["demo.session_minutes"])
    sessions = SessionStore(engine, redis, demo_minutes=demo_minutes)
    limiter = RateLimiter(redis)
    # CAPTCHA bypass is for the automated test environment only; Settings refuses it elsewhere.
    captcha = Captcha(
        settings.secret_key,
        redis,
        bypass=settings.captcha_bypass and settings.cg_env == "test",
    )
    notifier = Notifier(settings, engine)
    auth = AuthService(
        settings=settings, engine=engine, redis=redis, sessions=sessions, limiter=limiter,
        captcha=captcha, notifier=notifier,
    )  # fmt: skip
    llm = LlamaService(settings, redis)
    scans = ScanService(engine, llm, settings.max_upload_mb)
    scans.weather = WeatherService(settings, redis)
    scans.advice_v3 = settings.advice_format == "v3"
    scans.classifier = get_classifier(settings.leaf_classifier_mode, settings.leaf_classifier_dir)
    if redis is not None:
        scans.cache = AdviceCache(redis)
    if settings.retriever == "hybrid":
        scans.retriever = Retriever(
            engine, settings, min_cosine=float(defaults()["advice.rag_min_score"])
        )
    # disease names bias speech-to-text towards the words farmers use for them (Sarvam keyterms)
    keyterms = tuple(n for names in scans.kb.diseases.values() for n in names.values())
    stt = SttService(settings, redis, keyterms=keyterms)
    voice = VoiceAgent(settings, engine, llm, stt, scans)
    return Container(
        settings, engine, redis, sessions, limiter, captcha, notifier, auth, UsersService(engine),
        llm, scans, voice, FeedbackService(engine), AlertNotifier(settings, engine),
        SimulationService(engine, scans), KbAdminService(engine, settings.retriever, scans.cache),
    )  # fmt: skip
