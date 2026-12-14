import base64
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from app.core.config import ConfigError, Settings

GOOD = {
    "cg_env": "production",
    "secret_key": "x" * 40,
    "app_base_url": "https://app.example.org",
    "database_url": "postgresql://u:p@h:6543/db",
    "trusted_hosts": ["api.example.org"],
    "redis_url": "redis://:pw@redis.internal:6379/0",
    "sms_provider": "disabled",
    "email_provider": "disabled",
}


def make(**over):
    return Settings(_env_file=None, **{**GOOD, **over})


def test_defaults_are_development_and_safe():
    s = Settings(_env_file=None)
    assert s.cg_env == "development"
    assert s.cors_origins == []
    assert s.is_production is False


def test_valid_production_accepted():
    assert make().is_production


@pytest.mark.parametrize(
    "over",
    [
        {"secret_key": ""},
        {"secret_key": "change-me"},
        {"secret_key": "short"},
        {"app_base_url": "http://app.example.org"},
        {"cors_origins": ["*"]},
        {"cors_origins": ["http://insecure.example.org"]},
        {"trusted_hosts": ["*"]},
        {"database_url": ""},
        {"redis_url": ""},
        {"captcha_bypass": True},
        {"sms_provider": "console"},
        {"email_provider": "console"},
    ],
)
def test_insecure_production_refused(over):
    with pytest.raises((ConfigError, ValidationError)):
        make(**over)


@pytest.mark.parametrize("token", ["", "   "])
def test_real_sms_without_a_token_is_refused_in_production(token):
    with pytest.raises((ConfigError, ValidationError)) as exc:
        make(sms_provider="bdbulksms", sms_api_token=token)
    assert "SMS_API_TOKEN" in str(exc.value)


def test_real_sms_with_a_token_is_accepted_in_production():
    s = make(sms_provider="bdbulksms", sms_api_token="not-a-real-token")
    assert s.sms_provider == "bdbulksms"
    assert "api.bdbulksms.net" in s.outbound_allowlist


def test_unknown_sms_provider_is_refused():
    with pytest.raises(ValidationError):
        make(sms_provider="twilio")


def test_error_message_never_contains_secret_value():
    with pytest.raises((ConfigError, ValidationError)) as exc:
        make(secret_key="change-me")
    assert "change-me" not in str(exc.value)


def test_staging_is_treated_as_production():
    with pytest.raises((ConfigError, ValidationError)):
        make(cg_env="staging", secret_key="")


def test_out_of_range_pool_size_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_pool_size=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_pool_size=500)


def test_invalid_env_value_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, cg_env="prod")


def test_origin_for_links_prefers_public_origin():
    assert make(public_origin="https://x.example.org/").origin_for_links == "https://x.example.org"
    assert make().origin_for_links == "https://app.example.org"


@pytest.mark.security
@pytest.mark.parametrize("env", ["test", "development"])
def test_hosted_platform_refuses_test_and_development_modes(monkeypatch, env):
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(ConfigError):
        Settings(_env_file=None, cg_env=env)
    monkeypatch.delenv("RENDER")
    assert Settings(_env_file=None, cg_env=env).cg_env == env  # locally they are fine


# --- temporary phone-verification skip (DECISIONS D-043) ------------------------------------------
def _ahead(**delta: float) -> datetime:
    return datetime.now(UTC) + timedelta(**delta)


def test_phone_verification_defaults_to_sms_and_is_never_skipped():
    s = Settings(_env_file=None)
    assert s.phone_verification == "sms"
    assert s.phone_verification_skip_until is None
    assert s.phone_verification_skipped(datetime.now(UTC)) is False


def test_skip_without_an_expiry_is_refused_in_production():
    with pytest.raises(ConfigError, match="PHONE_VERIFICATION_SKIP_UNTIL") as exc:
        make(phone_verification="skip")
    assert "skip" in str(exc.value).lower()


def test_skip_more_than_seven_days_ahead_is_refused_in_production():
    with pytest.raises(ConfigError, match="at most 7 days"):
        make(phone_verification="skip", phone_verification_skip_until=_ahead(days=8))


def test_skip_with_a_short_expiry_is_accepted_and_active_until_then():
    until = _ahead(days=2)
    s = make(phone_verification="skip", phone_verification_skip_until=until)
    assert s.phone_verification_skipped(datetime.now(UTC)) is True
    assert s.phone_verification_skipped(until) is False  # the expiry itself is already off
    assert s.phone_verification_skipped(until + timedelta(seconds=1)) is False


def test_an_expired_skip_starts_but_is_inactive():
    s = make(phone_verification="skip", phone_verification_skip_until=_ahead(hours=-1))
    assert s.phone_verification_skipped(datetime.now(UTC)) is False


def test_skip_without_expiry_is_inactive_outside_production():
    s = Settings(_env_file=None, phone_verification="skip")
    assert s.phone_verification_skipped(datetime.now(UTC)) is False


def test_expiry_without_skip_does_nothing():
    s = make(phone_verification_skip_until=_ahead(days=1))
    assert s.phone_verification_skipped(datetime.now(UTC)) is False


@pytest.mark.parametrize("value", ["2026-12-14T18:00:00", "tomorrow", ""])
def test_expiry_must_be_a_date_with_a_timezone(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, phone_verification="skip", phone_verification_skip_until=value)


def test_expiry_parses_utc_text_from_the_environment(monkeypatch):
    monkeypatch.setenv("PHONE_VERIFICATION", "skip")
    monkeypatch.setenv("PHONE_VERIFICATION_SKIP_UNTIL", "2026-12-14T18:00:00Z")
    s = Settings(_env_file=None)
    assert s.phone_verification_skip_until == datetime(2026, 12, 14, 18, tzinfo=UTC)
    assert s.phone_verification_skipped(datetime(2026, 12, 14, 17, 59, tzinfo=UTC)) is True
    assert s.phone_verification_skipped(datetime(2026, 12, 14, 18, 0, 1, tzinfo=UTC)) is False


def test_unknown_phone_verification_value_is_refused():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, phone_verification="off")


# --- voice agent (DECISIONS D-044) ----------------------------------------------------------------
def test_voice_is_off_by_default_and_sarvam_is_allow_listed():
    s = Settings(_env_file=None)
    assert s.voice_mode == "off"
    assert s.stt_provider == "sarvam" and s.stt_model == "saaras:v4" and s.stt_language == "bn-IN"
    assert s.voice_max_seconds == 120 and s.voice_retention_days == 30
    assert "api.sarvam.ai" in s.outbound_allowlist


def test_live_voice_with_sarvam_needs_a_key_in_production():
    with pytest.raises(ConfigError, match="STT_API_KEY") as exc:
        make(voice_mode="live", stt_provider="sarvam", stt_api_key="")
    assert "sk_" not in str(exc.value)
    assert make(voice_mode="live", stt_api_key="not-a-real-key").voice_mode == "live"
    # text_only and browser speech recognition send no audio to us: no key needed
    assert make(voice_mode="text_only").voice_mode == "text_only"
    assert make(voice_mode="live", stt_provider="browser").stt_provider == "browser"


@pytest.mark.parametrize("mode", ["live", "text_only"])
def test_fake_speech_to_text_is_refused_in_production(mode):
    with pytest.raises(ConfigError, match="STT_PROVIDER=fake"):
        make(voice_mode=mode, stt_provider="fake")


def test_fake_speech_to_text_is_allowed_for_local_development():
    s = Settings(_env_file=None, voice_mode="live", stt_provider="fake")
    assert s.stt_provider == "fake"


@pytest.mark.parametrize(
    "over",
    [
        {"voice_mode": "on"},
        {"stt_provider": "whisper"},
        {"voice_max_seconds": 121},
        {"voice_max_seconds": 0},
        {"voice_retention_days": 0},
        {"stt_daily_call_cap": -1},
    ],
)
def test_voice_settings_out_of_range_are_refused(over):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **over)


# --- P6 / P8 settings (D-054, D-055) ---------------------------------------------------------------
_PUB = (
    base64.urlsafe_b64encode(b"\x04" + b"\x01" * 64).decode().rstrip("=")
)  # format only, not a key
_PRIV = base64.urlsafe_b64encode(b"\x02" * 32).decode().rstrip("=")
VAPID = {"vapid_public_key": _PUB, "vapid_private_key": _PRIV, "vapid_subject": "mailto:a@b.org"}


@pytest.mark.parametrize("missing", sorted(VAPID))
def test_half_configured_web_push_is_refused_in_production(missing):
    with pytest.raises(ConfigError, match="VAPID") as exc:
        make(**{**VAPID, missing: ""})
    assert _PRIV not in str(exc.value)


@pytest.mark.parametrize("subject", ["a@b.org", "http://example.org", "javascript:x"])
def test_vapid_subject_must_be_mailto_or_https(subject):
    with pytest.raises(ConfigError, match="VAPID_SUBJECT"):
        make(**{**VAPID, "vapid_subject": subject})


def test_full_web_push_or_none_is_accepted():
    assert make(**VAPID).vapid_public_key == _PUB
    assert make(**{**VAPID, "vapid_subject": "https://example.org"}).vapid_subject
    assert make().vapid_public_key == ""


def test_fallback_model_must_differ_from_the_primary():
    s = make()
    with pytest.raises(ConfigError, match="LLM_FALLBACK_MODEL"):
        make(llm_fallback_model=s.llm_model)
    assert make(llm_fallback_model="another-model").llm_fallback_model == "another-model"


@pytest.mark.parametrize("price", [-0.01, 1.5])
def test_llm_prices_out_of_range_are_rejected(price):
    with pytest.raises(ValidationError):
        make(llm_cost_per_1k_input_usd=price)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("vapid_public_key", "xyz123"),
        ("vapid_public_key", _PRIV),  # a private key pasted into the public slot
        ("vapid_private_key", _PUB),  # and the other way round
        ("vapid_private_key", "not base64url!"),
        ("vapid_private_key", "-----BEGIN PRIVATE KEY-----"),
    ],
)
def test_malformed_vapid_keys_are_refused_without_echoing_them(field, value):
    with pytest.raises(ConfigError, match=field.upper()) as exc:
        make(**{**VAPID, field: value})
    assert value not in str(exc.value)
