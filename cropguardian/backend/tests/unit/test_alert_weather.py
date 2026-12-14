"""Weather risk band, fixed alert templates and the Open-Meteo client (Gantt P8; D-055)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.http import AllowListedClient
from app.domain import alert_templates, outbreak_rules
from app.domain.outbreak_rules import Weather, risk_band
from app.services.scans import load_kb
from app.services.weather import WeatherService, parse_forecast


# --- risk band (pure) ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("weather", "band"),
    [
        (Weather(90, 25, 20, 30), "high"),
        (Weather(90, 6, 20, 30), "high"),
        (Weather(88, 0, 20, 30), "medium"),
        (Weather(75, 6, 20, 30), "medium"),
        (Weather(75, 0, 20, 30), "low"),
        (Weather(50, 0, 20, 30), "low"),
        (Weather(85, 20, 20, 30), "high"),  # both edges included
        (Weather(69.9, 4.9, 20, 30), "low"),  # just under both edges
    ],
)
def test_risk_band_edges(weather: Weather, band: str) -> None:
    assert risk_band(weather).band == band


@pytest.mark.parametrize(
    "weather",
    [
        Weather(101, 0, 20, 30),
        Weather(50, -1, 20, 30),
        Weather(50, 0, 31, 30),
        Weather(50, 0, 20, 60),
    ],
)
def test_impossible_numbers_count_as_unknown(weather: Weather) -> None:
    assert risk_band(weather) == outbreak_rules.Risk("unknown", ("weather_invalid",))


def test_no_weather_is_unknown_never_an_error() -> None:
    assert risk_band(None).band == "unknown"


def test_every_division_has_a_weather_point() -> None:
    assert set(outbreak_rules.DIVISION_POINTS) == set(outbreak_rules.DIVISIONS)
    for lat, lon in outbreak_rules.DIVISION_POINTS.values():
        assert 20.5 <= lat <= 26.7 and 88.0 <= lon <= 92.7  # inside Bangladesh


# --- templates + validator (pure) -----------------------------------------------------------------
KB = load_kb()


def facts(disease: str = "brown_spot", region: str = "BD-C", count: int = 4, band: str = "high"):
    names = KB.diseases[disease]
    division = outbreak_rules.DIVISIONS[region]
    return alert_templates.AlertFacts(
        names["bn"], names["en"], division[0], division[1], count, 7, band
    )


@pytest.mark.parametrize("disease", sorted(KB.diseases))
@pytest.mark.parametrize("region", sorted(outbreak_rules.DIVISIONS))
def test_every_disease_and_division_renders_valid_text(disease: str, region: str) -> None:
    f = facts(disease, region)
    bn, en = alert_templates.render(f)
    assert alert_templates.validate_alert_text(bn, f, lang="bn") == []
    assert alert_templates.validate_alert_text(en, f, lang="en") == []
    assert bn.startswith(alert_templates.UNVERIFIED_BN) and "৪টি" in bn


@pytest.mark.parametrize(
    ("message", "problem"),
    [
        ("সতর্কতা: ঢাকায় ৪টি ছবি", "unverified_label_missing"),
        (alert_templates.UNVERIFIED_BN + ": ৯৯টি ছবি", "number_not_in_facts"),
        (alert_templates.UNVERIFIED_BN + ": ট্রাইসাইক্লাজল দিন", "chemical_named"),
        (alert_templates.UNVERIFIED_BN + ": https://x.example", "markup_or_link"),
        (alert_templates.UNVERIFIED_BN + "ক" * 700, "too_long"),
    ],
)
def test_validator_catches_each_problem(message: str, problem: str) -> None:
    assert problem in alert_templates.validate_alert_text(message, facts(), lang="bn")


def test_an_unknown_band_cannot_render() -> None:
    with pytest.raises(ValueError, match="band"):
        alert_templates.render(facts(band="extreme"))


# --- Open-Meteo client -------------------------------------------------------------------------
FORECAST = {
    "hourly": {"relative_humidity_2m": [80, 90, None, 100]},
    "daily": {
        "precipitation_sum": [10.0, 5.5, 0],
        "temperature_2m_min": [21.0, 22.5, 20.4],
        "temperature_2m_max": [30.1, 31.0, 29.0],
    },
}


def test_parse_forecast_summarises_and_refuses_bad_shapes() -> None:
    assert parse_forecast(FORECAST) == Weather(90.0, 15.5, 20.4, 31.0)
    assert parse_forecast({}) is None
    assert (
        parse_forecast({"hourly": {"relative_humidity_2m": []}, "daily": FORECAST["daily"]}) is None
    )
    assert parse_forecast({"hourly": {"relative_humidity_2m": ["x"]}, "daily": {}}) is None
    assert parse_forecast("not a dict") is None


class FakeRedis:
    def __init__(self, fail: bool = False) -> None:
        self.data: dict[str, str] = {}
        self.fail = fail

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise RedisError("down")
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int) -> None:
        if self.fail:
            raise RedisError("down")
        self.data[key] = value


def weather_service(handler: Any, redis: Any = None, **kw: Any) -> tuple[WeatherService, list[str]]:
    seen: list[str] = []

    def wrapped(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return handler(req)

    s = Settings(_env_file=None, cg_env="test", **kw)  # type: ignore[call-arg]
    client = AllowListedClient(
        frozenset(s.outbound_allowlist), transport=httpx.MockTransport(wrapped)
    )
    return WeatherService(s, redis if redis is not None else FakeRedis(), client), seen


async def test_fetches_the_division_point_once_then_uses_the_cache() -> None:
    svc, seen = weather_service(lambda r: httpx.Response(200, json=FORECAST))
    first = await svc.for_division("BD-C")
    second = await svc.for_division("BD-C")
    assert first == second == Weather(90.0, 15.5, 20.4, 31.0)
    assert len(seen) == 1
    assert seen[0].startswith(
        "https://api.open-meteo.com/v1/forecast?latitude=23.81&longitude=90.41"
    )


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(503),
        lambda r: httpx.Response(200, content=b"not json"),
        lambda r: httpx.Response(200, json={"hourly": {}}),
    ],
    ids=["5xx", "non-json", "malformed"],
)
async def test_a_broken_feed_gives_none(handler: Any) -> None:
    svc, _ = weather_service(handler)
    assert await svc.for_division("BD-C") is None


async def test_network_errors_and_unknown_regions_give_none_without_a_call() -> None:
    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=req)

    svc, seen = weather_service(boom)
    assert await svc.for_division("BD-C") is None
    assert await svc.for_division("BD-Z") is None
    assert len(seen) == 1


async def test_disabled_or_redis_down_still_works_safely() -> None:
    svc, seen = weather_service(lambda r: httpx.Response(200, json=FORECAST), weather_enabled=False)
    assert await svc.for_division("BD-C") is None and seen == []
    svc, seen = weather_service(lambda r: httpx.Response(200, json=FORECAST), FakeRedis(fail=True))
    assert await svc.for_division("BD-C") == Weather(90.0, 15.5, 20.4, 31.0)  # no cache, still OK


async def test_a_host_outside_the_allow_list_is_never_called() -> None:
    svc, seen = weather_service(
        lambda r: httpx.Response(200, json=FORECAST), weather_base_url="https://evil.example"
    )
    assert await svc.for_division("BD-C") is None and seen == []


def test_cached_value_round_trips() -> None:
    w = Weather(90.0, 15.5, 20.4, 31.0)
    assert Weather(**json.loads(json.dumps(w.__dict__))) == w


# --- map k-anonymity (D-055; found on the live site 2026-12-14: total 5 next to a cell of 6) ----
@pytest.mark.parametrize(
    ("count", "shown"),
    [(0, 0), (1, "<5"), (4, "<5"), (5, 5), (6, 5), (9, 5), (10, 10), (14, 10), (101, 100)],
)
def test_map_cells_and_totals_use_the_same_rounding(count, shown):
    from app.services.scans import _k_anon

    assert _k_anon(count) == shown
