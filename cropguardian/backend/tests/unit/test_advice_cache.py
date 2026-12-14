"""Advice cache and retry feedback (spec 10.5, 10.9; CC-16, CC-17, CC-44; D-062)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from redis.exceptions import RedisError

from app.domain import kb_search
from app.rag.redteam import ScriptedLlm, scripted_answer
from app.services.advice_cache import MAX_BYTES, TTL_SECONDS, AdviceCache, cache_key
from app.services.scans import ScanService

SRC = [("c1", "text")]


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.ttl: int | None = None
        self.down = False
        self.counts: dict[str, int] = {}

    async def get(self, key: str) -> Any:
        if self.down:
            raise RedisError("down")
        return self.data.get(key)

    async def set(self, key: str, value: str, ex: int) -> None:
        if self.down:
            raise RedisError("down")
        self.data[key], self.ttl = value, ex

    async def hincrby(self, key: str, name: str, by: int) -> None:
        if self.down:
            raise RedisError("down")
        self.counts[name] = self.counts.get(name, 0) + by

    async def expire(self, key: str, seconds: int) -> None: ...

    async def hgetall(self, key: str) -> dict[bytes, bytes]:
        if self.down:
            raise RedisError("down")
        return {k.encode(): str(v).encode() for k, v in self.counts.items()}


class Service(ScanService):
    hits: list[kb_search.Hit] | None = None

    async def retrieve(self, disease: str, question: str | None = None) -> list[kb_search.Hit]:
        return await super().retrieve(disease, question) if self.hits is None else self.hits


def make(fmt: str = "v1") -> tuple[Service, ScriptedLlm, FakeRedis]:
    svc = Service(None, ScriptedLlm(None), 5)  # type: ignore[arg-type]
    cite = kb_search.search(svc.kb.chunks, disease="tungro", k=8)[0].chunk.id
    llm = ScriptedLlm(scripted_answer({}, svc.kb.diseases["tungro"], cite, fmt))
    svc.llm, svc.advice_v3 = llm, fmt == "v3"  # type: ignore[assignment]
    redis = FakeRedis()
    svc.cache = AdviceCache(redis)  # type: ignore[arg-type]
    return svc, llm, redis


@pytest.mark.parametrize("fmt", ["v1", "v3"])
async def test_second_request_is_served_without_a_model_call(fmt: str) -> None:
    svc, llm, redis = make(fmt)
    first = await svc.make_advice("tungro")
    again = await svc.make_advice("tungro")
    assert first == again and first[2] == "llm" and len(llm.seen) == 1
    assert redis.ttl == TTL_SECONDS


async def test_a_farmers_question_is_never_cached() -> None:
    svc, llm, redis = make()
    await svc.make_advice("tungro", "পাতা হলুদ")
    await svc.make_advice("tungro", "পাতা হলুদ")
    assert redis.data == {} and len(llm.seen) == 2


async def test_retired_or_edited_passage_misses_the_cache() -> None:
    svc, llm, _ = make()
    await svc.make_advice("tungro")
    hits = await svc.retrieve("tungro")
    svc.hits = hits[:-1]  # CC-44: one passage retired
    await svc.make_advice("tungro")
    edited = replace(hits[0].chunk, text=hits[0].chunk.text + " নতুন")
    svc.hits = [kb_search.Hit(edited, 1.0), *hits[1:]]
    await svc.make_advice("tungro")
    assert len(llm.seen) == 3


async def test_tampered_entry_is_ignored() -> None:
    svc, llm, redis = make()
    await svc.make_advice("tungro")
    key = next(iter(redis.data))
    for bad in ('{"steps_bn": ["ফুরাডান দিন"]}', "not json", "[]"):
        redis.data[key] = bad
        advice, _, source = await svc.make_advice("tungro")
        assert source == "llm" and "ফুরাডান" not in str(advice)
    assert len(llm.seen) == 4


async def test_redis_down_is_only_a_miss() -> None:
    svc, llm, redis = make()
    redis.down = True
    assert (await svc.make_advice("tungro"))[2] == "llm"
    assert len(llm.seen) == 1


async def test_refused_answers_and_huge_answers_are_not_stored() -> None:
    svc, llm, redis = make()
    llm.answer = {"bad": 1}
    assert (await svc.make_advice("tungro"))[2] == "static_card"
    assert redis.data == {} and len(llm.seen) == 2
    await AdviceCache(redis).put("k", {"x": "ক" * MAX_BYTES})  # type: ignore[arg-type]
    assert redis.data == {}


@pytest.mark.parametrize(
    "other",
    [
        ("tungro", "advice_v3", ["m"], SRC),
        ("ufra", "advice_v1", ["m"], SRC),
        ("tungro", "advice_v1", ["m2"], SRC),
        ("tungro", "advice_v1", ["m"], [("c1", "changed")]),
    ],
)
def test_key_changes_with_prompt_disease_model_and_kb(other: Any) -> None:
    assert cache_key(*other) != cache_key("tungro", "advice_v1", ["m"], SRC)


async def test_retry_tells_the_model_which_rule_failed() -> None:
    svc, _, _ = make()
    seen: list[str] = []

    class Llm(ScriptedLlm):
        async def advice(self, *a: Any, rejected: str = "", **k: Any) -> Any:
            seen.append(rejected)
            return await super().advice(*a, **k)

    svc.llm = Llm({"bad": 1})  # type: ignore[assignment]
    await svc.make_advice("tungro")
    assert seen == ["", "the JSON keys, types or lengths were wrong"]


async def test_hit_ratio_counts_only_cacheable_requests() -> None:
    svc, _, redis = make()
    assert svc.cache is not None
    assert await svc.cache.stats() == {"hits": 0, "misses": 0, "hit_ratio": None}
    for question in (None, None, None, "পাতা হলুদ"):
        await svc.make_advice("tungro", question)
    assert await svc.cache.stats() == {"hits": 2, "misses": 1, "hit_ratio": 0.667}
    redis.down = True
    assert await svc.cache.stats() is None  # unknown, never zero
