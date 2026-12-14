"""Hot cache for main advice (spec 10.9; CC-44; DECISIONS D-062). Redis only, 24 h.

The key is a hash of the disease, the prompt version, the models and the exact passages retrieved
(ids and text). Retiring, editing or re-tagging a document changes the passages, so old advice can
never be served for it. Advice written for a farmer's own question is never cached. A hit is
validated again by the caller, so a tampered cache entry cannot reach a farmer.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from prometheus_client import Counter
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.logging import get_logger

TTL_SECONDS = 24 * 3600
MAX_BYTES = 20_000
log = get_logger("cg.advice_cache")
# spec 17.7: where the advice shown to farmers came from (per process, read through /metrics)
ADVICE_TOTAL = Counter("cg_advice_total", "Advice produced, by outcome", ["outcome"])


def _stats_key() -> str:
    return f"cg:advice_stats:{datetime.now(UTC).date().isoformat()}"


def cache_key(
    disease: str, prompt_version: str, models: Sequence[str], sources: Sequence[tuple[str, str]]
) -> str:
    raw = json.dumps(
        [disease, "rice", "bn-en", prompt_version, list(models), [list(s) for s in sources]],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return "cg:advice:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


class AdviceCache:
    """Every failure is a miss: the cache only saves time and money."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def get(self, key: str) -> Any:
        try:
            raw = await self.redis.get(key)
            return json.loads(raw) if raw else None
        except (RedisError, ValueError) as exc:
            log.warning("advice_cache_read_failed", error=type(exc).__name__)
            return None

    async def count(self, *, hit: bool) -> None:
        """Today's hits and misses, shared by every API process (spec 17.1 hit ratio)."""
        try:
            await self.redis.hincrby(_stats_key(), "hits" if hit else "misses", 1)
            await self.redis.expire(_stats_key(), 2 * 86_400)
        except RedisError as exc:
            log.warning("advice_cache_count_failed", error=type(exc).__name__)

    async def stats(self) -> dict[str, Any] | None:
        """None = unknown (Redis down), never shown as zero."""
        try:
            raw = await self.redis.hgetall(_stats_key())
            found = {(k.decode() if isinstance(k, bytes) else k): int(v) for k, v in raw.items()}
        except (RedisError, ValueError):
            return None
        hits, misses = found.get("hits", 0), found.get("misses", 0)
        ratio = round(hits / (hits + misses), 3) if hits + misses else None
        return {"hits": hits, "misses": misses, "hit_ratio": ratio}

    async def put(self, key: str, advice: dict[str, Any]) -> None:
        raw = json.dumps(advice, ensure_ascii=False)
        if len(raw.encode("utf-8")) > MAX_BYTES:
            return
        try:
            await self.redis.set(key, raw, ex=TTL_SECONDS)
        except RedisError as exc:
            log.warning("advice_cache_write_failed", error=type(exc).__name__)
