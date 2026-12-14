"""Meta Model API client (OpenAI-compatible endpoint): vision triage + Bangla advice (D-040).

Safety properties:
- every call goes through `AllowListedClient` (https, allow-listed host, no redirects, breaker);
- 20 s timeout, ONE retry on timeout / 5xx / 429, then the caller falls back (not sure / card);
- a per-day call cap in Redis stops runaway spend; if Redis is unreachable the cap fails CLOSED;
- an optional fallback model is tried ONCE when the first model is unavailable or returns no
  usable JSON; every attempt counts against the call cap (D-054);
- when the owner sets prices, the token cost of every reply is added to a per-day Redis counter
  and calls stop once LLM_DAILY_BUDGET_USD is spent (fails CLOSED like the cap);
- no personal data is ever put in a prompt: the image is a re-encoded JPEG with EXIF/GPS removed,
  and the advice prompt carries only the disease label and KB passages;
- the API key, prompts and model output are never logged (only model name, status and latency).
"""

from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.http import (
    AllowListedClient,
    CircuitBreaker,
    CircuitOpenError,
    HTTPError,
    OutboundBlockedError,
)
from app.core.logging import get_logger

PROMPT_DIR = Path(__file__).resolve().parent.parent / "ai" / "prompts"
VISION_PROMPT_VERSION = "vision_v2"  # v2 adds BRRI visual signs per label (D-041)
ADVICE_PROMPT_VERSION = "advice_v1"
ADVICE_QUESTION_PROMPT_VERSION = "advice_v2"  # the voice agent adds the farmer's question (D-044)
ADVICE_V3_PROMPT_VERSION = "advice_v3"  # per-step citations + English (D-062)
JUDGE_PROMPT_VERSION = "judge_v1"
INTENT_PROMPT_VERSION = "intent_v1"
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
log = get_logger("cg.llm")


def clean_api_key(raw: str) -> str:
    """Dashboard copy-paste often adds whitespace, quotes or a 'Bearer ' prefix; any of them turns a
    valid key into an HTTP 401. Normalise once; never log the value."""
    key = raw.strip().strip("\"'").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    return key


class LlmUnavailableError(Exception):
    """No answer: key missing, cap reached, breaker open, network/timeout or bad status."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@lru_cache
def prompt(name: str) -> str:
    if not re.fullmatch(r"[a-z]+_v\d+", name):
        raise ValueError("bad prompt name")
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")


def parse_json_object(text: str) -> dict[str, Any] | None:
    """Lenient extraction of ONE JSON object from model text (code fences / chatter tolerated)."""
    if not isinstance(text, str) or len(text) > 20_000:
        return None
    cleaned = _FENCE.sub("", text.strip())
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(cleaned[start : end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _content_text(payload: Any) -> str:
    """OpenAI-compatible shape: choices[0].message.content (string or list of parts)."""
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        # Native response shape retained for compatibility with older Meta API clients.
        try:
            content = payload["completion_message"]["content"]
        except (KeyError, TypeError):
            return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return str(content.get("text", ""))
    if isinstance(content, list):
        return "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
    return ""


@dataclass(frozen=True)
class LlmReply:
    data: dict[str, Any] | None
    model: str
    latency_ms: int
    fallback_used: bool = False
    cost_usd: float = 0.0


# Reasons after which a second model on the same host cannot help: the host is blocked or its
# breaker is open, or the request itself is wrong (4xx other than 429).
_NO_FALLBACK = frozenset({"not_configured", "daily_cap", "daily_budget"})


def _fallback_helps(reason: str) -> bool:
    if reason in _NO_FALLBACK or reason in {"CircuitOpenError", "OutboundBlockedError"}:
        return False
    return not (
        reason.startswith("http_4") and reason not in {"http_429", "http_400_response_format"}
    )


def usage_tokens(payload: Any) -> tuple[int, int]:
    """(input, output) tokens from an OpenAI-compatible `usage` block; (0, 0) when absent."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return 0, 0

    def _int(name: str) -> int:
        value = usage.get(name)
        return value if isinstance(value, int) and 0 <= value < 10_000_000 else 0

    return _int("prompt_tokens"), _int("completion_tokens")


class LlamaService:
    def __init__(
        self,
        settings: Settings,
        redis: Redis | None,
        client: AllowListedClient | None = None,
    ) -> None:
        self.settings = settings
        self.redis = redis
        self.client = client or AllowListedClient(
            frozenset(settings.outbound_allowlist),
            connect_timeout=5.0,
            read_timeout=settings.llm_timeout_s,
            breaker=CircuitBreaker(threshold=4, reset_seconds=60.0),
        )

    @property
    def api_key(self) -> str:
        return clean_api_key(self.settings.llama_api_key)

    @property
    def configured(self) -> bool:
        return bool(self.api_key) and self.settings.advice_mode == "live"

    async def _within_cap(self) -> bool:
        cap = self.settings.llm_daily_call_cap
        if cap <= 0 or self.redis is None:
            return False
        key = f"cg:llm_calls:{utcnow().date().isoformat()}"
        try:
            count = int(await self.redis.incr(key))
            if count == 1:
                await self.redis.expire(key, 2 * 86400)
        except RedisError:
            return False  # fail closed: no budget check, no spend
        return count <= cap

    @property
    def priced(self) -> bool:
        s = self.settings
        return s.llm_cost_per_1k_input_usd > 0 or s.llm_cost_per_1k_output_usd > 0

    def _budget_key(self) -> str:
        return f"cg:llm_cost_usd:{utcnow().date().isoformat()}"

    async def _within_budget(self) -> bool:
        """Unpriced = only the call cap applies. Priced = stop once today's cost reaches the
        budget; Redis down -> fail closed."""
        if not self.priced:
            return True
        if self.redis is None:
            return False
        try:
            spent = float(await self.redis.get(self._budget_key()) or 0.0)
        except (RedisError, ValueError):
            return False
        return spent < self.settings.llm_daily_budget_usd

    def cost_of(self, tokens_in: int, tokens_out: int) -> float:
        s = self.settings
        return round(
            tokens_in / 1000 * s.llm_cost_per_1k_input_usd
            + tokens_out / 1000 * s.llm_cost_per_1k_output_usd,
            6,
        )

    async def _record_cost(self, cost: float) -> None:
        if cost <= 0 or self.redis is None:
            return
        key = self._budget_key()
        try:
            await self.redis.incrbyfloat(key, cost)
            await self.redis.expire(key, 2 * 86400)
        except RedisError:
            log.warning("llm_cost_not_recorded")  # the next call's budget check fails closed

    @property
    def models(self) -> list[str]:
        primary = self.settings.llm_model
        fallback = self.settings.llm_fallback_model.strip()
        return [primary, fallback] if fallback and fallback != primary else [primary]

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        last = "unknown"
        for attempt in range(2):  # one retry
            # a retry is a real call to the provider, so it needs its own place under the cap
            if attempt and not await self._within_cap():
                break
            try:
                response = await self.client.request("POST", url, headers=headers, json=body)
            except (OutboundBlockedError, CircuitOpenError) as exc:
                raise LlmUnavailableError(type(exc).__name__) from exc
            except HTTPError as exc:
                last = type(exc).__name__
                continue
            if response.status_code == 400 and "response_format" in body and attempt == 0:
                body = {k: v for k, v in body.items() if k != "response_format"}
                last = "http_400_response_format"
                continue
            if response.status_code in (429, 500, 502, 503, 504):
                last = f"http_{response.status_code}"
                continue
            if response.status_code != 200:
                raise LlmUnavailableError(f"http_{response.status_code}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise LlmUnavailableError("non_json_body") from exc
            if not isinstance(payload, dict):
                raise LlmUnavailableError("non_object_body")
            return payload
        raise LlmUnavailableError(last)

    async def _complete(
        self, messages: list[dict[str, Any]], *, max_tokens: int, kind: str
    ) -> LlmReply:
        if not self.configured:
            raise LlmUnavailableError("not_configured")
        models = self.models
        last: LlmReply | None = None
        for index, model in enumerate(models):
            fallback = index > 0
            if not await self._within_cap():
                if last is not None:
                    return last  # the first model answered (unparsed); no budget for a second
                raise LlmUnavailableError("daily_cap")
            if not await self._within_budget():
                if last is not None:
                    return last
                raise LlmUnavailableError("daily_budget")
            body: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "max_completion_tokens": max_tokens,
                "reasoning_effort": "minimal",
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
            }
            started = time.monotonic()
            try:
                payload = await self._post(body)
            except LlmUnavailableError as exc:
                log.warning(
                    "llm_call_failed", kind=kind, model=model, fallback=fallback, reason=exc.reason
                )
                if index + 1 < len(models) and _fallback_helps(exc.reason):
                    continue
                if last is not None:
                    return last
                raise
            latency_ms = int((time.monotonic() - started) * 1000)
            data = parse_json_object(_content_text(payload))
            tokens_in, tokens_out = usage_tokens(payload)
            cost = self.cost_of(tokens_in, tokens_out)
            await self._record_cost(cost)
            log.info(
                "llm_call",
                kind=kind,
                model=model,
                fallback=fallback,
                # key names avoid the redactor's "token"/"lat" patterns (it matches substrings):
                # these are plain counts, and the cost line is unverifiable without them
                duration_ms=latency_ms,
                parsed=data is not None,
                usage_in=tokens_in,
                usage_out=tokens_out,
                cost_usd=cost,
            )
            last = LlmReply(
                data=data, model=model, latency_ms=latency_ms, fallback_used=fallback, cost_usd=cost
            )
            if data is not None:
                return last
            # no usable JSON ("invalid tool call"): the fallback model gets one try
        if last is None:  # unreachable: the loop returns, raises or sets `last`
            raise LlmUnavailableError("no_model")
        return last

    async def vision(self, jpeg: bytes) -> LlmReply:
        data_url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": prompt(VISION_PROMPT_VERSION)},
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Classify this photo. Reply with the JSON object only.",
                    },
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            },
        ]
        return await self._complete(messages, max_tokens=1_000, kind="vision")

    def advice_version(self, question: str | None) -> str:
        if self.settings.advice_format == "v3":
            return ADVICE_V3_PROMPT_VERSION
        return ADVICE_QUESTION_PROMPT_VERSION if question else ADVICE_PROMPT_VERSION

    async def advice(
        self,
        disease_bn: str,
        sources: list[tuple[str, str]],
        question: str | None = None,
        *,
        rejected: str = "",
    ) -> LlmReply:
        """`rejected` is the validator's fixed wording for why the last answer was refused.
        Grounded advice. With `question` (the voice agent; already scrubbed of personal data)
        the advice_v2 prompt lets the farmer's own words order the steps; it stays data."""
        passages = "\n".join(
            f'<source id="{cid}">{_strip_tags(text)}</source>' for cid, text in sources
        )
        asked = (
            f"<farmer_question>{_strip_tags(question)}</farmer_question>\n\n" if question else ""
        )
        user = f"রোগ: {_strip_tags(disease_bn)}\n\n{asked}{passages}\n\nএখন শুধু JSON অবজেক্টটি লিখুন।"
        if rejected:
            user += f"\nYour last answer was refused: {rejected}. Correct this."
        version = self.advice_version(question)
        messages = [
            {"role": "system", "content": prompt(version)},
            {"role": "user", "content": user},
        ]
        # the v3 answer also carries English text and per-step ids
        limit = 3_000 if version == ADVICE_V3_PROMPT_VERSION else 2_000
        return await self._complete(messages, max_tokens=limit, kind="advice")

    async def judge(self, advice_text: str, sources: list[tuple[str, str]]) -> LlmReply:
        """Faithfulness judge for the golden eval only (never used for a farmer's request)."""
        passages = "\n".join(
            f'<source id="{cid}">{_strip_tags(text)}</source>' for cid, text in sources
        )
        messages = [
            {"role": "system", "content": prompt(JUDGE_PROMPT_VERSION)},
            {"role": "user", "content": f"<advice>{_strip_tags(advice_text)}</advice>\n{passages}"},
        ]
        return await self._complete(messages, max_tokens=800, kind="judge")

    async def intent(
        self,
        question: str,
        *,
        diseases: dict[str, dict[str, str]],
        questions: list[tuple[str, str]],
        photo: str | None = None,
        previous: list[tuple[str, str]] | None = None,
    ) -> LlmReply:
        """Classify the farmer's words (voice agent, D-044). `question` must already be scrubbed;
        the reply is only a suggestion that `voice_policy.parse_intent` checks."""
        disease_lines = "\n".join(
            f"{code}: {_strip_tags(n.get('bn', ''))} ({_strip_tags(n.get('en', ''))})"
            for code, n in diseases.items()
        )
        question_lines = "\n".join(f"{qid}: {_strip_tags(text)}" for qid, text in questions)
        earlier = "\n".join(
            f"প্রশ্ন: {_strip_tags(q)} / উত্তর: {_strip_tags(a)}" for q, a in previous or []
        )
        user = (
            f"<diseases>\n{disease_lines}\n</diseases>\n"
            f"<questions>\n{question_lines}\n</questions>\n"
            f"<photo_diagnosis>{_strip_tags(photo) if photo else 'none'}</photo_diagnosis>\n"
            f"<previous>{earlier or 'none'}</previous>\n"
            f"<farmer_question>{_strip_tags(question)}</farmer_question>\n\n"
            "Reply with the JSON object only."
        )
        messages = [
            {"role": "system", "content": prompt(INTENT_PROMPT_VERSION)},
            {"role": "user", "content": user},
        ]
        return await self._complete(messages, max_tokens=400, kind="intent")

    async def aclose(self) -> None:
        await self.client.aclose()


def _strip_tags(text: str) -> str:
    """KB text is trusted-ish but still data: remove angle brackets so it cannot close <source>."""
    return text.replace("<", " ").replace(">", " ")
