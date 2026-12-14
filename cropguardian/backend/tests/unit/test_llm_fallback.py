"""LLM fallback model + cost accounting (Gantt P6 "adapter fallback tests"; DECISIONS D-054).

Exit check of the day: timeout, 429, 5xx and an invalid (non-JSON) reply each move to the
fallback model; both failing raises so the caller shows the static card; the budget fails closed.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.http import AllowListedClient
from app.services.llm import LlamaService, LlmUnavailableError, usage_tokens

GOOD = {"summary_bn": "ঠিক আছে"}


def settings(**kw: Any) -> Settings:
    base: dict[str, Any] = {
        "cg_env": "test",
        "llama_api_key": "k" * 20,
        "llm_daily_call_cap": 10,
        "llm_model": "primary-model",
        "llm_fallback_model": "fallback-model",
    }
    base.update(kw)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


class FakeRedis:
    def __init__(self, fail: bool = False, spent: float = 0.0) -> None:
        self.calls = 0
        self.fail = fail
        self.store: dict[str, float] = {}
        self.spent = spent

    async def incr(self, key: str) -> int:
        if self.fail:
            raise RedisError("down")
        self.calls += 1
        return self.calls

    async def expire(self, key: str, ttl: int) -> None:
        return None

    async def get(self, key: str) -> str | None:
        if self.fail:
            raise RedisError("down")
        value = self.store.get(key, self.spent)
        return str(value) if value else None

    async def incrbyfloat(self, key: str, amount: float) -> float:
        self.store[key] = self.store.get(key, self.spent) + amount
        return self.store[key]


def ok(obj: Any, usage: dict[str, int] | None = None) -> httpx.Response:
    body: dict[str, Any] = {"choices": [{"message": {"content": json.dumps(obj)}}]}
    if usage is not None:
        body["usage"] = usage
    return httpx.Response(200, json=body)


def service(
    by_model: dict[str, Any], redis: Any = None, **kw: Any
) -> tuple[LlamaService, list[str]]:
    """`by_model[model]` is a Response or an exception class raised for that model."""
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        model = json.loads(req.content)["model"]
        seen.append(model)
        outcome = by_model[model]
        if isinstance(outcome, type) and issubclass(outcome, Exception):
            raise outcome("boom", request=req)
        return outcome

    s = settings(**kw)
    client = AllowListedClient(
        frozenset(s.outbound_allowlist), transport=httpx.MockTransport(handler)
    )
    return LlamaService(s, redis if redis is not None else FakeRedis(), client), seen


async def ask(svc: LlamaService) -> Any:
    return await svc.advice("বাদামি দাগ", [("c1", "উৎস")])


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout, httpx.Response(429), httpx.Response(503), httpx.Response(500)],
    ids=["timeout", "429", "503", "500"],
)
async def test_a_failing_first_model_moves_to_the_fallback(failure: Any) -> None:
    svc, seen = service({"primary-model": failure, "fallback-model": ok(GOOD)})
    reply = await ask(svc)
    assert reply.data == GOOD
    assert reply.model == "fallback-model" and reply.fallback_used
    # one retry on the first model (existing behaviour), then the fallback once
    assert seen == ["primary-model", "primary-model", "fallback-model"]


async def test_an_invalid_reply_without_json_moves_to_the_fallback() -> None:
    svc, seen = service({"primary-model": ok("no json here"), "fallback-model": ok(GOOD)})
    reply = await ask(svc)
    assert reply.data == GOOD and reply.fallback_used
    assert seen == ["primary-model", "fallback-model"]


async def test_two_invalid_replies_return_the_unparsed_reply_so_the_caller_uses_the_card() -> None:
    svc, _ = service({"primary-model": ok("nope"), "fallback-model": ok("still nope")})
    reply = await ask(svc)
    assert reply.data is None


async def test_both_models_down_raise_so_the_caller_shows_the_static_card() -> None:
    svc, seen = service(
        {"primary-model": httpx.Response(503), "fallback-model": httpx.Response(502)}
    )
    with pytest.raises(LlmUnavailableError) as err:
        await ask(svc)
    assert err.value.reason == "http_502"
    assert seen.count("fallback-model") == 2  # the fallback also gets its one retry


async def test_a_rejected_request_does_not_try_the_fallback() -> None:
    svc, seen = service({"primary-model": httpx.Response(401), "fallback-model": ok(GOOD)})
    with pytest.raises(LlmUnavailableError) as err:
        await ask(svc)
    assert err.value.reason == "http_401"
    assert seen == ["primary-model"]


async def test_without_a_fallback_model_only_the_first_is_called() -> None:
    svc, seen = service({"primary-model": httpx.Response(503)}, llm_fallback_model="")
    with pytest.raises(LlmUnavailableError):
        await ask(svc)
    assert set(seen) == {"primary-model"}


async def test_every_attempt_counts_against_the_daily_call_cap() -> None:
    redis = FakeRedis()
    svc, seen = service(
        {"primary-model": ok("nope"), "fallback-model": ok(GOOD)}, redis, llm_daily_call_cap=1
    )
    reply = await ask(svc)
    assert reply.data is None  # cap reached before the fallback: the unparsed first reply returns
    assert seen == ["primary-model"]


async def test_cost_is_recorded_from_usage_when_prices_are_set() -> None:
    redis = FakeRedis()
    svc, _ = service(
        {"primary-model": ok(GOOD, {"prompt_tokens": 2000, "completion_tokens": 500})},
        redis,
        llm_cost_per_1k_input_usd=0.001,
        llm_cost_per_1k_output_usd=0.004,
    )
    reply = await ask(svc)
    assert reply.cost_usd == pytest.approx(0.004)
    assert sum(redis.store.values()) == pytest.approx(0.004)


async def test_the_daily_budget_stops_calls_once_spent() -> None:
    redis = FakeRedis(spent=2.5)
    svc, seen = service(
        {"primary-model": ok(GOOD)},
        redis,
        llm_cost_per_1k_input_usd=0.001,
        llm_daily_budget_usd=2.0,
    )
    with pytest.raises(LlmUnavailableError) as err:
        await ask(svc)
    assert err.value.reason == "daily_budget" and seen == []


async def test_the_budget_fails_closed_when_redis_is_down() -> None:
    class BudgetDown(FakeRedis):
        async def get(self, key: str) -> str | None:
            raise RedisError("down")

    svc, seen = service({"primary-model": ok(GOOD)}, BudgetDown(), llm_cost_per_1k_input_usd=0.001)
    with pytest.raises(LlmUnavailableError) as err:
        await ask(svc)
    assert err.value.reason == "daily_budget" and seen == []


async def test_unpriced_means_no_cost_figure_and_no_budget_check() -> None:
    redis = FakeRedis(spent=999.0)
    svc, _ = service(
        {"primary-model": ok(GOOD, {"prompt_tokens": 10, "completion_tokens": 10})}, redis
    )
    reply = await ask(svc)
    assert reply.data == GOOD and reply.cost_usd == 0.0 and redis.store == {}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"usage": {"prompt_tokens": 3, "completion_tokens": 4}}, (3, 4)),
        ({"usage": {"prompt_tokens": -1, "completion_tokens": "x"}}, (0, 0)),
        ({}, (0, 0)),
        ("not a dict", (0, 0)),
    ],
)
def test_usage_tokens_reads_only_sane_integers(payload: Any, expected: tuple[int, int]) -> None:
    assert usage_tokens(payload) == expected


def test_llm_call_log_keys_survive_redaction():
    """Found on the live logs 2026-12-14: `tokens_in` and `latency_ms` were masked by the
    secret filter (substrings "token" and "lat"), which made the cost line unverifiable."""
    from app.core.logging import REDACTED, redact

    line = redact({"duration_ms": 812, "usage_in": 1200, "usage_out": 300, "cost_usd": 0.0028})
    assert REDACTED not in line.values()
    assert redact({"tokens_in": 1})["tokens_in"] == REDACTED  # why the keys were renamed


@pytest.mark.parametrize("cap", [1, 2, 3, 5])
async def test_retries_count_against_the_daily_cap(cap: int) -> None:
    """A failing provider must never receive more calls than the cap (found under load, D-063)."""
    svc, seen = service(
        {"primary-model": httpx.Response(503), "fallback-model": httpx.Response(503)},
        llm_daily_call_cap=cap,
    )
    for _ in range(4):
        with pytest.raises(LlmUnavailableError):
            await ask(svc)
    assert len(seen) <= cap
