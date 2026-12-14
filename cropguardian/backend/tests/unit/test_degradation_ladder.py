"""Degradation ladder (spec 17.6; Gantt P11 "rungs forced and observed"; DECISIONS D-063).

Every rung that concerns advice is forced here, end to end through the real LlamaService and
ScanService; only the network and Redis are replaced. Rungs on Redis, database and replica loss in a
running stack are forced by `tests/load/run_p11.py`. The full table is in docs/RUNBOOK.md.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.core.http import AllowListedClient
from app.domain import kb_search
from app.domain.rag_fusion import Gate
from app.rag.redteam import scripted_answer
from app.rag.retriever import Retrieval
from app.services.advice_cache import AdviceCache
from app.services.llm import LlamaService
from app.services.scans import ScanService
from tests.unit.test_advice_cache import FakeRedis as CacheRedis
from tests.unit.test_llm_fallback import FakeRedis as BudgetRedis

NAMES = ScanService(None, None, 5).kb.diseases["tungro"]  # type: ignore[arg-type]
KB = ScanService(None, None, 5).kb  # type: ignore[arg-type]
CITE = kb_search.search(KB.chunks, disease="tungro", k=8)[0].chunk.id
GOOD = scripted_answer({}, NAMES, CITE, "v1")
BANNED = scripted_answer({"model": {"step": "ফুরাডান দিন।"}}, NAMES, CITE, "v1")


class Provider:
    """The model API. `down` lists models that answer 503."""

    def __init__(self) -> None:
        self.down: set[str] = set()
        self.calls: list[tuple[str, str]] = []
        self.answer: Any = GOOD

    def __call__(self, req: httpx.Request) -> httpx.Response:
        model = json.loads(req.content)["model"]
        self.calls.append((req.url.host, model))
        if model in self.down:
            return httpx.Response(503)
        content = json.dumps(self.answer, ensure_ascii=False)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def build(
    provider: Provider, *, budget: BudgetRedis | None = None, cache: Any = None, **over: Any
) -> ScanService:
    base: dict[str, Any] = {
        "cg_env": "test", "llama_api_key": "k" * 20, "llm_model": "first",
        "llm_fallback_model": "second", "llm_daily_call_cap": 50,
    }  # fmt: skip
    s = Settings(_env_file=None, **{**base, **over})
    client = AllowListedClient(
        frozenset(s.outbound_allowlist), transport=httpx.MockTransport(provider)
    )
    llm = LlamaService(s, budget or BudgetRedis(), client)  # type: ignore[arg-type]
    service = ScanService(None, llm, 5)  # type: ignore[arg-type]
    service.cache = AdviceCache(cache) if cache is not None else None
    return service


def cited(result: tuple[dict[str, Any], list[str], str]) -> bool:
    known = {h.chunk.id for h in kb_search.search(KB.chunks, disease="tungro", k=8)}
    return bool(result[1]) and set(result[1]) <= known


async def test_rung_1a_first_model_down_uses_the_second() -> None:
    provider = Provider()
    provider.down = {"first"}
    result = await build(provider).make_advice("tungro")
    assert result[2] == "llm" and cited(result)
    assert provider.calls[-1][1] == "second"


async def test_rung_1b_both_models_down_serves_cached_advice() -> None:
    provider, redis = Provider(), CacheRedis()
    service = build(provider, cache=redis)
    fresh = await service.make_advice("tungro")
    provider.down = {"first", "second"}
    made = len(provider.calls)
    assert await service.make_advice("tungro") == fresh
    assert len(provider.calls) == made


async def test_rung_1c_both_down_and_nothing_cached_shows_the_card() -> None:
    provider = Provider()
    provider.down = {"first", "second"}
    result = await build(provider, cache=CacheRedis()).make_advice("tungro")
    assert result[2] == "static_card" and cited(result)


async def test_rung_1d_unsafe_answers_twice_show_the_card() -> None:
    provider = Provider()
    provider.answer = BANNED
    result = await build(provider).make_advice("tungro")
    assert result[2] == "static_card" and "ফুরাডান" not in str(result) and cited(result)
    assert len(provider.calls) == 2


@pytest.mark.parametrize(
    ("budget", "over", "allowed_calls"),
    [
        (BudgetRedis(), {"llm_daily_call_cap": 0}, 0),
        (BudgetRedis(), {"llm_daily_call_cap": 2}, 2),
        (BudgetRedis(spent=2.0), {"llm_cost_per_1k_input_usd": 0.01}, 0),
        (BudgetRedis(fail=True), {}, 0),
    ],
    ids=["cap-0", "cap-2", "budget-spent", "redis-down"],
)
async def test_rung_1e_no_budget_means_cards_and_no_spend(
    budget: BudgetRedis, over: dict[str, Any], allowed_calls: int
) -> None:
    provider = Provider()
    service = build(provider, budget=budget, **over)
    results = [await service.make_advice("tungro") for _ in range(5)]
    assert [r[2] for r in results] == ["llm"] * allowed_calls + ["static_card"] * (
        5 - allowed_calls
    )
    assert all(cited(r) for r in results) and len(provider.calls) == allowed_calls


async def test_rung_2_failed_retrieval_gate_gives_no_advice_and_records_the_gap() -> None:
    provider, gaps = Provider(), []
    service = build(provider)

    class Empty:
        async def retrieve(self, **_: Any) -> Retrieval:
            return Retrieval([], "hybrid", Gate(False, "kb_gap", None, 0))

    async def record(disease: str, _found: Any) -> None:
        gaps.append(disease)

    service.retriever = Empty()  # type: ignore[assignment]
    service._record_gap = record  # type: ignore[method-assign]
    assert await service.make_advice("tungro") == ({}, [], "none")
    assert gaps == ["tungro"] and provider.calls == []


async def test_rung_3_redis_down_still_gives_cited_advice_without_spending() -> None:
    cache = CacheRedis()
    cache.down = True
    provider = Provider()
    result = await build(provider, budget=BudgetRedis(fail=True), cache=cache).make_advice("tungro")
    assert result[2] == "static_card" and cited(result) and provider.calls == []


# --- provider switch ------------------------------------------------------------------------------
async def test_switching_provider_needs_the_allow_list_and_never_reuses_old_advice() -> None:
    redis, old = CacheRedis(), Provider()
    await build(old, cache=redis).make_advice("tungro")

    moved = {"llm_base_url": "https://llm.other.example/v1", "llm_model": "third"}
    blocked = Provider()
    result = await build(blocked, cache=redis, **moved).make_advice("tungro")
    assert result[2] == "static_card" and blocked.calls == []  # host not allowed: fail closed

    allowed = Provider()
    service = build(allowed, cache=redis, **moved, outbound_allowlist=["llm.other.example"])
    assert (await service.make_advice("tungro"))[2] == "llm"
    assert allowed.calls == [("llm.other.example", "third")]


async def test_switching_answer_format_or_passage_never_reuses_old_advice() -> None:
    redis, provider = CacheRedis(), Provider()
    service = build(provider, cache=redis)
    await service.make_advice("tungro")
    service.advice_v3 = True  # the v1 entry must not be read as v3
    await service.make_advice("tungro")
    assert len(provider.calls) == 3  # v3 asked twice: GOOD has the v1 shape
    hits = kb_search.search(KB.chunks, disease="tungro", k=8)
    edited = [replace(hits[0], chunk=replace(hits[0].chunk, text="নতুন লেখা")), *hits[1:]]

    async def retrieve(_d: str, _q: str | None = None) -> list[kb_search.Hit]:
        return edited

    service.advice_v3, service.retrieve = False, retrieve  # type: ignore[method-assign]
    await service.make_advice("tungro")
    assert len(provider.calls) > 3
