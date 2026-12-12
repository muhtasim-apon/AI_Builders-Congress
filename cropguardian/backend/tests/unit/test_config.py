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
    s = make(sms_provider="bdbulksms", sms_api_token="tok-123456789")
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


# --- voice agent (plan.md P4, DECISIONS D-043) ----------------------------------------------------
def test_voice_is_off_by_default_and_uses_muse_spark_1_2():
    s = Settings(_env_file=None)
    assert s.voice_mode == "off"
    assert s.stt_model == "muse-spark-1.2"
    assert s.voice_max_seconds == 30 and s.voice_max_audio_kb == 1024


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"voice_mode": "live"}, "STT_API_KEY or LLAMA_API_KEY"),
        ({"voice_mode": "live", "stt_api_key": "  ", "llama_api_key": ""}, "STT_API_KEY"),
        ({"voice_mode": "live", "stt_provider": "disabled", "llama_api_key": "k"}, "STT_PROVIDER"),
        ({"stt_base_url": "http://api.meta.ai/v1"}, "STT_BASE_URL"),
        ({"stt_provider": "fake"}, "STT_PROVIDER=fake"),
        ({"voice_mode": "live", "stt_provider": "fake", "llama_api_key": "k"}, "STT_PROVIDER=fake"),
    ],
)
def test_unsafe_voice_configuration_is_refused_in_production(over, needle):
    with pytest.raises((ConfigError, ValidationError)) as exc:
        make(**over)
    assert needle in str(exc.value)
    assert "k" * 3 not in str(exc.value)  # never echoes a key value


@pytest.mark.parametrize(
    "over",
    [
        {"voice_mode": "live", "llama_api_key": "llama-key-value"},
        {"voice_mode": "live", "stt_api_key": "stt-key-value"},
        {"voice_mode": "text_only"},
        {"voice_mode": "off", "stt_provider": "disabled"},
    ],
)
def test_safe_voice_configuration_is_accepted(over):
    assert make(**over).is_production


@pytest.mark.parametrize(
    "over",
    [{"voice_max_seconds": 61}, {"voice_max_seconds": 4}, {"voice_max_audio_kb": 4096},
     {"stt_daily_call_cap": -1}, {"voice_retention_days": 0}],
)  # fmt: skip
def test_voice_limits_are_bounded(over):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **over)
