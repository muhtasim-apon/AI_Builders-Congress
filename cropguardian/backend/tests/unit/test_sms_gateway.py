"""Real SMS through BD Bulk SMS (DECISIONS D-042): reply parsing, the outbound request, background
dispatch and log hygiene. No test talks to the real provider."""

import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest
from structlog.testing import capture_logs

from app.core.config import Settings
from app.core.http import AllowListedClient
from app.services.notify import Notifier
from app.services.sms import BdBulkSmsGateway, SmsResult, classify_reply

URL = "https://api.bdbulksms.net/api.php"
ALLOW = frozenset({"api.bdbulksms.net"})
TOKEN = "not-a-real-token-sms"  # distinctive, so the "never logged" checks mean something
PHONE = "+8801711223344"
CODE = "482913"


def reply(status: str, statusmsg: str) -> str:
    return json.dumps([{"to": PHONE, "message": "m", "status": status, "statusmsg": statusmsg}])


# --- classify_reply (pure) ------------------------------------------------------------------
def test_sent_reply_is_success():
    assert classify_reply(200, reply("SENT", f"SMS Sent Successfully To {PHONE}")) == SmsResult(
        True, "sent"
    )


@pytest.mark.parametrize(
    ("statusmsg", "reason"),
    [
        (f"Invalid Token {TOKEN}", "invalid_token"),
        ("You have entered invalid number ! your input number is 0123", "invalid_number"),
        ("Insufficient Balance", "no_balance"),
        ("Your credit is over", "no_balance"),
        ("Something else went wrong", "rejected"),
    ],
)
def test_failed_replies_map_to_coarse_reasons(statusmsg, reason):
    result = classify_reply(200, reply("FAILED", statusmsg))
    assert result == SmsResult(False, reason)


@pytest.mark.security
def test_reason_never_carries_the_providers_text():
    # statusmsg echoes the token and the number back; none of it may reach a log
    result = classify_reply(200, reply("FAILED", f"Invalid Token {TOKEN} for {PHONE}"))
    assert TOKEN not in result.reason
    assert PHONE not in result.reason
    assert "88017" not in result.reason


@pytest.mark.parametrize(
    "body",
    ["not json", "", "{}", "[]", '["x"]', '{"status": "SENT"}', "null", "Ok: SMS Sent"],
)
def test_unexpected_bodies_are_bad_responses(body):
    assert classify_reply(200, body) == SmsResult(False, "bad_response")


@pytest.mark.parametrize("status_code", [301, 400, 401, 429, 500, 503])
def test_non_200_is_a_failure_whatever_the_body(status_code):
    assert classify_reply(status_code, reply("SENT", "ok")) == SmsResult(
        False, f"http_{status_code}"
    )


# --- the outbound request -------------------------------------------------------------------
def gateway_with(handler, url=URL, allow=ALLOW):
    client = AllowListedClient(allow, transport=httpx.MockTransport(handler))
    return BdBulkSmsGateway(TOKEN, url, allow, client=client)


@pytest.mark.security
async def test_request_is_a_post_with_the_token_in_the_body_not_the_url():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["form"] = parse_qs(request.content.decode())
        return httpx.Response(200, text=reply("SENT", "ok"))

    gateway = gateway_with(handler)
    assert await gateway.send(PHONE, "code 482913") == SmsResult(True, "sent")
    assert seen["method"] == "POST"
    assert seen["url"] == URL + "?json"
    assert TOKEN not in seen["url"]
    assert PHONE not in seen["url"]
    assert seen["form"] == {"to": [PHONE], "message": ["code 482913"], "token": [TOKEN]}
    await gateway.aclose()


async def test_configured_url_query_is_replaced_by_json():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, text=reply("SENT", "ok"))

    gateway = gateway_with(handler, url=URL + "?foo=bar")
    await gateway.send(PHONE, "x")
    assert seen["url"] == URL + "?json"
    await gateway.aclose()


async def test_network_error_is_reported_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    gateway = gateway_with(handler)
    assert await gateway.send(PHONE, "x") == SmsResult(False, "network")
    await gateway.aclose()


@pytest.mark.security
async def test_host_outside_the_allow_list_is_blocked_before_any_request():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=reply("SENT", "ok"))

    gateway = gateway_with(handler, url="https://evil.example.com/api.php")
    assert await gateway.send(PHONE, "x") == SmsResult(False, "blocked")
    assert calls == []
    await gateway.aclose()


async def test_circuit_opens_after_repeated_server_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    gateway = gateway_with(handler)
    reasons = [(await gateway.send(PHONE, "x")).reason for _ in range(6)]
    assert reasons[:5] == ["http_502"] * 5
    assert reasons[5] == "circuit_open"
    await gateway.aclose()


@pytest.mark.parametrize("token", ["", "   "])
def test_gateway_refuses_an_empty_token(token):
    with pytest.raises(ValueError, match="token"):
        BdBulkSmsGateway(token, URL, ALLOW)


# --- Notifier: background dispatch and log hygiene ------------------------------------------
class FakeGateway:
    def __init__(self, result: SmsResult | None = None, delay: float = 0.0, error: bool = False):
        self.result = result or SmsResult(True, "sent")
        self.delay = delay
        self.error = error
        self.calls: list[tuple[str, str]] = []
        self.closed = False

    async def send(self, phone: str, body: str) -> SmsResult:
        self.calls.append((phone, body))
        await asyncio.sleep(self.delay)
        if self.error:
            raise RuntimeError(f"boom {phone}")
        return self.result

    async def aclose(self) -> None:
        self.closed = True


def notifier(gateway=None, **over):
    settings = Settings(
        _env_file=None,
        **{"sms_provider": "bdbulksms", "sms_api_token": TOKEN, **over},
    )
    return Notifier(settings, engine=None, sms_gateway=gateway)


def assert_no_secrets(logs):
    text = json.dumps(logs, default=str)
    for secret in (PHONE, PHONE[1:], "01711223344", CODE, TOKEN):
        assert secret not in text


@pytest.mark.security
async def test_sms_is_sent_in_the_background_and_the_request_does_not_wait():
    gateway = FakeGateway(delay=0.3)
    n = notifier(gateway)
    with capture_logs() as logs:
        loop = asyncio.get_running_loop()
        started = loop.time()
        await n.send_sms_otp(PHONE, CODE, "bn")
        assert loop.time() - started < 0.1  # returned before the provider answered
        await n.drain()
    assert len(gateway.calls) == 1
    phone, body = gateway.calls[0]
    assert phone == PHONE
    assert CODE in body
    events = [entry["event"] for entry in logs]
    assert "sms_otp_dispatched" in events
    assert "sms_otp_delivered" in events
    assert_no_secrets(logs)


@pytest.mark.security
async def test_failed_delivery_is_logged_with_a_reason_and_nothing_personal():
    n = notifier(FakeGateway(result=SmsResult(False, "invalid_token")))
    with capture_logs() as logs:
        await n.send_sms_otp(PHONE, CODE)
        await n.drain()
    failed = [entry for entry in logs if entry["event"] == "sms_otp_failed"]
    assert failed
    assert failed[0]["reason"] == "invalid_token"
    assert_no_secrets(logs)


@pytest.mark.security
async def test_gateway_exception_is_contained_and_logged_without_its_message():
    n = notifier(FakeGateway(error=True))
    with capture_logs() as logs:
        await n.send_sms_otp(PHONE, CODE)  # must not raise
        await n.drain()
    failed = [entry for entry in logs if entry["event"] == "sms_otp_failed"]
    assert failed
    assert failed[0]["reason"] == "exception"
    assert failed[0]["error_type"] == "RuntimeError"
    assert_no_secrets(logs)  # the exception text contained the phone number


async def test_missing_token_in_development_warns_and_sends_nothing():
    n = notifier(None, sms_api_token="")
    with capture_logs() as logs:
        await n.send_sms_otp(PHONE, CODE)
        await n.drain()
    assert any(
        entry["event"] == "sms_otp_not_sent" and entry["reason"] == "no_token" for entry in logs
    )
    assert_no_secrets(logs)


@pytest.mark.parametrize("provider", ["disabled", "console"])
async def test_other_providers_never_touch_the_gateway(provider, capsys):
    gateway = FakeGateway()
    n = notifier(gateway, sms_provider=provider)
    await n.send_sms_otp(PHONE, CODE)
    await n.drain()
    assert gateway.calls == []


async def test_aclose_waits_for_pending_sms_and_closes_the_gateway():
    gateway = FakeGateway(delay=0.05)
    n = notifier(gateway)
    await n.send_sms_otp(PHONE, CODE)
    await n.aclose()
    assert len(gateway.calls) == 1
    assert gateway.closed is True
