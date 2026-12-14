"""Open-Meteo forecast per division for outbreak drafts (Gantt P8; DECISIONS D-055).

- one request per division (its head-quarter city, `outbreak_rules.DIVISION_POINTS`), never a farm
  location; no key, no personal data in the request;
- through `AllowListedClient` (https, allow-listed host, no redirects, circuit breaker, timeouts);
- cached in Redis for 3 hours; Redis or the feed down -> `None` -> risk band "unknown" (an alert is
  never blocked or delayed by weather).
"""

from __future__ import annotations

import json
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.http import (
    AllowListedClient,
    CircuitBreaker,
    CircuitOpenError,
    HTTPError,
    OutboundBlockedError,
)
from app.core.logging import get_logger
from app.domain.outbreak_rules import DIVISION_POINTS, Weather

CACHE_SECONDS = 3 * 3600
FORECAST_DAYS = 3
log = get_logger("cg.weather")


def parse_forecast(payload: Any) -> Weather | None:
    """Summarise Open-Meteo's `hourly.relative_humidity_2m` + `daily` arrays; None if malformed."""
    try:
        humidity = [float(v) for v in payload["hourly"]["relative_humidity_2m"] if v is not None]
        daily = payload["daily"]
        rain = [float(v) for v in daily["precipitation_sum"] if v is not None]
        tmin = [float(v) for v in daily["temperature_2m_min"] if v is not None]
        tmax = [float(v) for v in daily["temperature_2m_max"] if v is not None]
    except (KeyError, TypeError, ValueError):
        return None
    if not (humidity and rain and tmin and tmax):
        return None
    return Weather(
        humidity_mean=round(sum(humidity) / len(humidity), 1),
        rain_mm=round(sum(rain), 1),
        temp_min=min(tmin),
        temp_max=max(tmax),
    )


class WeatherService:
    def __init__(
        self, settings: Settings, redis: Redis | None, client: AllowListedClient | None = None
    ) -> None:
        self.settings = settings
        self.redis = redis
        self.client = client or AllowListedClient(
            frozenset(settings.outbound_allowlist),
            connect_timeout=3.0,
            read_timeout=6.0,
            breaker=CircuitBreaker(threshold=3, reset_seconds=300.0),
        )

    def url(self, region_code: str) -> str:
        lat, lon = DIVISION_POINTS[region_code]
        return (
            f"{self.settings.weather_base_url.rstrip('/')}/v1/forecast?latitude={lat}"
            f"&longitude={lon}&hourly=relative_humidity_2m"
            "&daily=precipitation_sum,temperature_2m_min,temperature_2m_max"
            f"&forecast_days={FORECAST_DAYS}&timezone=Asia%2FDhaka"
        )

    async def for_division(self, region_code: str) -> Weather | None:
        if region_code not in DIVISION_POINTS or not self.settings.weather_enabled:
            return None
        key = f"cg:weather:{region_code}"
        cached = await self._cache_get(key)
        if cached is not None:
            return cached
        try:
            response = await self.client.request("GET", self.url(region_code))
        except (OutboundBlockedError, CircuitOpenError, HTTPError) as exc:
            log.warning("weather_unavailable", region=region_code, reason=type(exc).__name__)
            return None
        if response.status_code != 200:
            log.warning("weather_unavailable", region=region_code, reason=response.status_code)
            return None
        try:
            weather = parse_forecast(response.json())
        except ValueError:
            weather = None
        if weather is None:
            log.warning("weather_unavailable", region=region_code, reason="malformed")
            return None
        await self._cache_set(key, weather)
        return weather

    async def _cache_get(self, key: str) -> Weather | None:
        if self.redis is None:
            return None
        try:
            raw = await self.redis.get(key)
            return Weather(**json.loads(raw)) if raw else None
        except (RedisError, ValueError, TypeError):
            return None

    async def _cache_set(self, key: str, weather: Weather) -> None:
        if self.redis is None:
            return
        try:
            await self.redis.set(key, json.dumps(weather.__dict__), ex=CACHE_SECONDS)
        except RedisError:
            log.warning("weather_cache_unavailable")

    async def aclose(self) -> None:
        await self.client.aclose()
