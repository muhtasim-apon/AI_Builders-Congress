"""The real pywebpush, offline (D-057): keys in the format `npx web-push generate-vapid-keys`
prints are accepted, the message is end-to-end encrypted for the subscriber, and the request is
VAPID-signed. Nothing leaves the machine: the HTTP session is a stub."""

from __future__ import annotations

import base64
import json
import os
from typing import Any

import http_ece
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

pywebpush = pytest.importorskip("pywebpush")


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def raw_keypair() -> tuple[ec.EllipticCurvePrivateKey, str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_numbers().private_value.to_bytes(32, "big")
    pub = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return key, b64u(priv), b64u(pub)


class StubSession:
    def __init__(self, status: int = 201) -> None:
        self.calls: list[dict[str, Any]] = []
        self.status = status

    def post(self, url: str, **kw: Any) -> Any:
        self.calls.append({"url": url, **kw})
        return type(
            "R", (), {"status_code": self.status, "reason": "", "text": "", "headers": {}}
        )()


def test_real_pywebpush_encrypts_for_the_subscriber_and_signs_with_vapid():
    _vkey, vapid_priv, vapid_pub = raw_keypair()
    sub_key, _sub_priv, sub_pub = raw_keypair()
    auth = os.urandom(16)
    session = StubSession()
    body = json.dumps({"title": "কাকতাড়ুয়া", "body": "সম্ভাব্য প্রাদুর্ভাব"}, ensure_ascii=False)
    pywebpush.webpush(
        subscription_info={
            "endpoint": "https://fcm.googleapis.com/fcm/send/abc",
            "keys": {"p256dh": sub_pub, "auth": b64u(auth)},
        },
        data=body,
        vapid_private_key=vapid_priv,
        vapid_claims={"sub": "mailto:ops@example.org"},
        timeout=5,
        requests_session=session,
    )
    (call,) = session.calls
    assert call["url"] == "https://fcm.googleapis.com/fcm/send/abc"
    headers = {k.lower(): v for k, v in call["headers"].items()}
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["authorization"].startswith("vapid t=") and vapid_pub in headers["authorization"]
    assert "সম্ভাব্য".encode() not in call["data"]  # the push service only sees ciphertext
    plain = http_ece.decrypt(
        call["data"], private_key=sub_key, auth_secret=auth, version="aes128gcm"
    )
    assert json.loads(plain) == json.loads(body)


def test_a_gone_subscription_surfaces_its_status_for_removal():
    _k, vapid_priv, _p = raw_keypair()
    _s, _sp, sub_pub = raw_keypair()
    with pytest.raises(pywebpush.WebPushException) as exc:
        pywebpush.webpush(
            subscription_info={
                "endpoint": "https://fcm.googleapis.com/fcm/send/old",
                "keys": {"p256dh": sub_pub, "auth": b64u(os.urandom(16))},
            },
            data="x",
            vapid_private_key=vapid_priv,
            vapid_claims={"sub": "mailto:ops@example.org"},
            requests_session=StubSession(status=410),
        )
    # alert_notify reads exc.response.status_code to drop the subscription at once
    assert exc.value.response.status_code == 410
