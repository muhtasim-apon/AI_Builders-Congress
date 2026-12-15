"""Typed configuration (spec section 6.1) with production safety validation.

Why: a misconfigured production stack (debug on, wildcard CORS, default secrets, plain-HTTP origin)
must refuse to start rather than run insecurely (spec 0.2.3, "fail closed", 16.14).
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os
import re
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_SECRETS = {"", "change-me", "changeme", "secret", "password", "dev-secret"}
_MIN_SECRET_LEN = 32
# Longest a temporary phone-verification skip may be set for in production (DECISIONS D-043).
MAX_VERIFICATION_SKIP = timedelta(days=7)
DEV_SECRET = "dev-only-secret-key-never-use-in-production-0000"  # noqa: S105


def _default_env() -> Literal["development", "production"]:
    """Render sets RENDER=true on every service. If CG_ENV was forgotten there, assume production so
    the strict validation below runs (and refuses to start) instead of silently running in dev mode
    with /docs enabled and a localhost-only host list."""
    return "production" if os.environ.get("RENDER") else "development"


def _b64url_len(value: str) -> int:
    """Decoded length of a base64url string, or -1 when it is not base64url."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value):
        return -1
    try:
        return len(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (binascii.Error, ValueError):
        return -1


class ConfigError(RuntimeError):
    """Raised when production configuration is unsafe. Message never contains secret values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    # --- core ---------------------------------------------------------------------------------
    cg_env: Literal["development", "test", "staging", "production"] = Field(
        default_factory=_default_env
    )
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    app_base_url: str = "http://localhost:5173"
    api_base_url: str = "http://localhost:8000"
    serve_spa: bool = False
    secret_key: str = ""
    cors_origins: list[str] = Field(default_factory=list)
    trusted_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )

    # --- data ---------------------------------------------------------------------------------
    database_url: str = ""  # runtime connection (app role set per transaction)
    migration_database_url: str = ""  # Alembic only (owner role)
    db_pool_size: int = Field(default=5, ge=1, le=50)
    redis_url: str = ""
    jobs_mode: Literal["inprocess", "worker", "off"] = "inprocess"

    # --- storage ------------------------------------------------------------------------------
    s3_endpoint_url: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"
    storage_bucket_scans: str = "scans"
    storage_bucket_models: str = "models"
    max_upload_mb: int = Field(default=5, ge=1, le=20)

    # --- LLM (Meta Model API, OpenAI-compatible endpoint; DECISIONS D-040) ---------------------
    # The key is typed into the Render dashboard only; it is never logged or echoed.
    llama_api_key: str = ""
    llm_base_url: str = "https://api.meta.ai/v1"
    llm_model: str = "muse-spark-1.3"
    llm_timeout_s: float = Field(default=20.0, ge=2, le=60)
    llm_daily_call_cap: int = Field(default=400, ge=0, le=20_000)  # hard stop on spend per day
    llm_daily_budget_usd: float = Field(default=2.0, ge=0)
    # Second model tried once when the first times out, is rate-limited, errors (5xx) or returns
    # no usable JSON (Gantt P6 "fallback"; D-054). Empty = no fallback.
    llm_fallback_model: str = ""
    # Price per 1,000 tokens from the provider's price page, typed by the owner. Both 0 = the
    # price is unknown, so only LLM_DAILY_CALL_CAP limits spend (no invented cost figure).
    llm_cost_per_1k_input_usd: float = Field(default=0.0, ge=0, le=1.0)
    llm_cost_per_1k_output_usd: float = Field(default=0.0, ge=0, le=1.0)
    advice_mode: Literal["live", "static"] = "live"

    # --- Web Push for approved alerts (spec 3: pywebpush + VAPID; DECISIONS D-055). All three
    # empty = in-app notifications only. The private key is a secret: Render dashboard only.
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = ""  # mailto: or https: contact the push services may use

    # --- KB embeddings (spec 10.3; DECISIONS D-059). keyword_only until the cut-over: the API never
    # downloads a model; EMBEDDER_DIR must hold model.int8.onnx + tokenizer.json with the pinned
    # SHA-256s (app/rag/embedder.py). Any load failure -> keyword_only, logged and on /health.
    embeddings_mode: Literal["hybrid", "keyword_only"] = "keyword_only"
    embedder_dir: str = ""
    embedder_threads: int = Field(default=1, ge=1, le=4)

    # --- KB retrieval for advice (spec 10.4; DECISIONS D-060). legacy = in-memory search over the
    # bundled BRRI chunks. hybrid = Postgres (needs migration 0007 + `ingest load`). Only a database
    # without the kb tables falls back to legacy; any other error gives no advice, so a retired
    # document can never come back through an outage (CC-44). Stays legacy until the cut-over.
    retriever: Literal["legacy", "hybrid"] = "legacy"
    # --- local leaf classifier (DECISIONS D-066). shadow = its guess is stored in the staff-only
    # triage record next to the vision model's; it never changes a farmer's result. Needs numpy +
    # onnxruntime (requirements-embed.txt) and LEAF_CLASSIFIER_DIR/classifier.fp32.onnx with the
    # pinned SHA-256 (app/ml/leaf_classifier.py). Any load failure -> off, logged and on /health.
    leaf_classifier_mode: Literal["off", "shadow"] = "off"
    leaf_classifier_dir: str = ""
    # Advice answer format (D-062). v1 = the measured live prompts. v3 = a citation for every step,
    # English text and rules V1-V10; longer answers, so switch only after `eval_golden.py --live`.
    advice_format: Literal["v1", "v3"] = "v1"

    # --- weather for outbreak drafts (Open-Meteo, no key; DECISIONS D-055) ----------------------
    weather_enabled: bool = True
    weather_base_url: str = "https://api.open-meteo.com"

    # --- outbound allow-list (spec 16.7 / 17.3) -----------------------------------------------
    outbound_allowlist: list[str] = Field(
        default_factory=lambda: [
            "api.meta.ai",
            "api.open-meteo.com",
            "api.bdbulksms.net",
            "api.sarvam.ai",
        ]
    )

    # --- voice agent (phase 13, DECISIONS D-044) ----------------------------------------------
    # off = kill switch (every voice endpoint 404s). text_only = typed questions and answer buttons.
    # live = microphone too. Speech-to-text: sarvam (server; the key is a Render secret, never
    # logged), browser (the phone transcribes and sends text) or fake (local development/tests).
    voice_mode: Literal["off", "text_only", "live"] = "off"
    stt_provider: Literal["sarvam", "browser", "fake"] = "sarvam"
    stt_api_key: str = ""
    stt_base_url: str = "https://api.sarvam.ai"
    stt_model: str = "saaras:v4"
    stt_language: str = "bn-IN"
    stt_timeout_s: float = Field(default=15.0, ge=2, le=60)
    stt_daily_call_cap: int = Field(default=300, ge=0, le=20_000)
    # Whole question. Sarvam's REST call takes at most 30 s, so the phone records in pieces of
    # VOICE_SEGMENT_SECONDS and each piece is one STT call. 120 s keeps the encrypted transcript
    # inside the voice_turns.transcript_enc limit (8000 chars).
    voice_max_seconds: int = Field(default=120, ge=5, le=120)
    voice_max_audio_bytes: int = Field(default=1_048_576, ge=10_000, le=5_000_000)  # per piece
    voice_retention_days: int = Field(default=30, ge=1, le=365)

    # --- identity (Phase 1) -------------------------------------------------------------------
    public_origin: str = ""  # origin used in emailed links; defaults to app_base_url
    # bdbulksms = real SMS through BD Bulk SMS (Green Web), DECISIONS D-042. The token is typed
    # into the Render dashboard only; it is never logged or echoed.
    sms_provider: Literal["console", "disabled", "bdbulksms"] = "console"
    sms_api_token: str = ""
    sms_api_url: str = "https://api.bdbulksms.net/api.php"
    email_provider: Literal["console", "disabled"] = "console"
    # Temporary switch while the SMS gateway is not approved (DECISIONS D-043): "skip" lets a
    # PENDING farmer finish sign-up with the right password. It is active only until the expiry,
    # so a forgotten switch turns itself off. Default "sms" = the code must be confirmed.
    phone_verification: Literal["sms", "skip"] = "sms"
    phone_verification_skip_until: AwareDatetime | None = None
    demo_enabled: bool = False
    demo_seed_on_start: bool = False
    trusted_proxy_hops: int = Field(
        default=0, ge=0, le=3
    )  # proxies in front that append X-Forwarded-For
    captcha_bypass: bool = False  # honoured ONLY when cg_env == "test"

    # --- observability ------------------------------------------------------------------------
    sentry_dsn: str = ""
    metrics_token: str = ""

    @property
    def origin_for_links(self) -> str:
        return (self.public_origin or self.app_base_url).rstrip("/")

    @property
    def is_production(self) -> bool:
        return self.cg_env in ("production", "staging")

    def phone_verification_skipped(self, now: datetime) -> bool:
        """True only while a skip is switched on AND its expiry is still ahead (fails closed)."""
        until = self.phone_verification_skip_until
        return self.phone_verification == "skip" and until is not None and now < until

    @model_validator(mode="after")
    def _validate_production(self) -> Settings:  # noqa: PLR0912
        if os.environ.get("RENDER") and self.cg_env not in ("production", "staging"):
            # CG_ENV=test enables the test router and CAPTCHA bypass; development opens /docs.
            # A hosted service must never run in either mode, whatever the dashboard says.
            raise ConfigError(
                "insecure configuration: CG_ENV must be production or staging on Render"
            )
        if not self.is_production:
            if not self.secret_key:
                self.secret_key = DEV_SECRET  # keeps HMAC/AES features usable in dev and tests
            return self
        problems: list[str] = []
        weak = self.secret_key.lower() in _INSECURE_SECRETS or hmac.compare_digest(
            self.secret_key, DEV_SECRET
        )
        if weak or len(self.secret_key) < _MIN_SECRET_LEN:
            problems.append("SECRET_KEY missing, default or shorter than 32 chars")
        if not self.app_base_url.startswith("https://"):
            problems.append("APP_BASE_URL must be https in production")
        if "*" in self.cors_origins:
            problems.append("CORS wildcard is forbidden")
        if any(not o.startswith("https://") for o in self.cors_origins):
            problems.append("every CORS origin must be https in production")
        if "*" in self.trusted_hosts:
            problems.append("TRUSTED_HOSTS wildcard is forbidden")
        if not self.database_url:
            problems.append("DATABASE_URL is required")
        if not self.redis_url:
            problems.append(
                "REDIS_URL is required (sessions and rate limits fail closed without it)"
            )
        if self.captcha_bypass:
            problems.append("CAPTCHA_BYPASS is forbidden outside the test environment")
        if self.sms_provider == "console":
            problems.append("SMS_PROVIDER=console prints codes to logs: use disabled")
        if self.sms_provider == "bdbulksms" and not self.sms_api_token.strip():
            problems.append("SMS_API_TOKEN is required when SMS_PROVIDER=bdbulksms")
        if self.email_provider == "console":
            problems.append("EMAIL_PROVIDER=console prints links to logs: use disabled")
        if self.voice_mode == "live" and self.stt_provider == "sarvam" and not self.stt_api_key:
            problems.append("STT_API_KEY is required when VOICE_MODE=live and STT_PROVIDER=sarvam")
        if self.stt_provider == "fake" and self.voice_mode != "off":
            problems.append("STT_PROVIDER=fake is for local development and tests only")
        vapid = (self.vapid_public_key, self.vapid_private_key, self.vapid_subject)
        if any(vapid) and not all(vapid):
            problems.append("VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY and VAPID_SUBJECT go together")
        if self.vapid_subject and not self.vapid_subject.startswith(("mailto:", "https://")):
            problems.append("VAPID_SUBJECT must be a mailto: or https: contact")
        # A mistyped key would otherwise fail on every push, silently. Raw base64url keys as
        # printed by `npx web-push generate-vapid-keys`: public = 65-byte P-256 point, private = 32.
        if self.vapid_public_key and _b64url_len(self.vapid_public_key) != 65:
            problems.append("VAPID_PUBLIC_KEY must be a base64url P-256 public key (65 bytes)")
        if self.vapid_private_key and _b64url_len(self.vapid_private_key) != 32:
            problems.append("VAPID_PRIVATE_KEY must be a base64url P-256 private key (32 bytes)")
        if self.llm_fallback_model and self.llm_fallback_model == self.llm_model:
            problems.append("LLM_FALLBACK_MODEL must differ from LLM_MODEL")
        problems.extend(self._verification_skip_problems())
        if problems:
            # Only the *names* of failed checks are reported; values are never echoed.
            raise ConfigError("insecure production configuration: " + "; ".join(problems))
        return self

    def _verification_skip_problems(self) -> list[str]:
        if self.phone_verification != "skip":
            return []
        until = self.phone_verification_skip_until
        if until is None:
            return ["PHONE_VERIFICATION=skip needs PHONE_VERIFICATION_SKIP_UNTIL"]
        if until > datetime.now(UTC) + MAX_VERIFICATION_SKIP:
            return ["PHONE_VERIFICATION_SKIP_UNTIL must be at most 7 days ahead"]
        return []


@lru_cache
def get_settings() -> Settings:
    return Settings()
