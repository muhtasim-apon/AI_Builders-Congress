"""Advice feedback (Gantt P6 "feedback endpoint"; D-054) through the real app, Postgres RLS, Redis."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.api.identity_support import Api, needs_services, sql
from tests.api.test_voice_api import (
    SURE,
    StubLlm,
    farmer,
    install,
    result,
    start,
    turn,
    voice_app,
)

pytestmark = [pytest.mark.integration, needs_services]


def own_scan(api: Api, advice_source: str = "static_card") -> str:
    """A scan row of this farmer (inserted directly: the vision model is not called here)."""
    me = api.get("/api/v1/me").json()
    scan_id = str(uuid.uuid4())
    sql(
        "INSERT INTO scans (id, tenant_id, user_id, idempotency_key, image_sha256, region_code, "
        "status, disease, confidence_band, advice_source) "
        "VALUES (%s, 'real', %s, %s, %s, 'BD-C', 'diagnosed', 'brown_spot', 'high', %s)",
        (scan_id, me["id"], uuid.uuid4().hex, "a" * 64, advice_source),
    )
    return scan_id


def advised_turn(api: Api, app: Any) -> str:
    conv = start(api)
    done = result(api, app, turn(api, conv["id"], text="পাতায় তিলের মতো বাদামি দাগ"))
    assert done["action"] == "advise", done
    return str(done["id"])


def test_a_farmer_rates_their_scan_and_can_change_their_mind():
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner = farmer(api)
        scan_id = own_scan(owner)
        r = owner.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": False, "reason": "unclear"})
        assert r.status_code == 200, r.text
        assert r.json()["helpful"] is False and r.json()["reason"] == "unclear"
        r = owner.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": True, "reason": "worked"})
        assert r.status_code == 200 and r.json()["helpful"] is True
        rows = sql("SELECT helpful, reason FROM advice_feedback WHERE scan_id = %s", (scan_id,))
        assert rows == [(True, "worked")]  # one row per farmer per scan, updated


def test_the_scan_shows_the_farmers_own_answer_so_the_question_is_not_asked_again():
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner = farmer(api)
        scan_id = own_scan(owner)
        assert owner.get(f"/api/v1/scans/{scan_id}").json()["my_feedback"] is None
        owner.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": False})
        assert owner.get(f"/api/v1/scans/{scan_id}").json()["my_feedback"] is False
        owner.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": True})
        assert owner.get(f"/api/v1/scans/{scan_id}").json()["my_feedback"] is True
        listed = owner.get("/api/v1/scans").json()["scans"]
        assert all("my_feedback" not in s for s in listed)  # only the single-result view


def test_a_farmer_rates_an_advice_turn():
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner = farmer(api)
        turn_id = advised_turn(owner, app)
        r = owner.post(f"/api/v1/voice/turns/{turn_id}/feedback", {"helpful": True})
        assert r.status_code == 200, r.text
        assert sql("SELECT count(*) FROM advice_feedback WHERE turn_id = %s", (turn_id,)) == [(1,)]


def test_foreign_missing_or_adviceless_targets_are_404():
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner, stranger = farmer(api), farmer(api)
        scan_id = own_scan(owner)
        turn_id = advised_turn(owner, app)
        assert (
            stranger.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": True}).status_code == 404
        )
        assert (
            stranger.post(f"/api/v1/voice/turns/{turn_id}/feedback", {"helpful": True}).status_code
            == 404
        )
        missing = str(uuid.uuid4())
        assert owner.post(f"/api/v1/scans/{missing}/feedback", {"helpful": True}).status_code == 404
        assert owner.post("/api/v1/scans/not-a-uuid/feedback", {"helpful": True}).status_code == 404
        no_advice = own_scan(owner, advice_source="none")
        assert (
            owner.post(f"/api/v1/scans/{no_advice}/feedback", {"helpful": True}).status_code == 404
        )
        assert sql("SELECT count(*) FROM advice_feedback WHERE scan_id = %s", (scan_id,)) == [(0,)]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"helpful": True, "reason": "made_up"}, 422),
        ({"helpful": "maybe"}, 422),
        ({}, 422),
        ({"helpful": True, "comment": "free text is not accepted"}, 422),
    ],
)
def test_invalid_feedback_is_refused(body: dict[str, Any], status: int):
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner = farmer(api)
        scan_id = own_scan(owner)
        assert owner.post(f"/api/v1/scans/{scan_id}/feedback", body).status_code == status


def test_staff_cannot_give_feedback_and_see_only_counts():
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner = farmer(api)
        scan_id = own_scan(owner)
        assert owner.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": True}).status_code == 200
        reviewer = api.spawn()
        assert reviewer.post("/api/v1/demo/session", {"role": "DEMO_REVIEWER"}).status_code == 201
        assert (
            reviewer.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": True}).status_code == 403
        )
        stats = reviewer.get("/api/v1/scans-stats").json()
        # the demo reviewer sees the demo tenant only: the real farmer's feedback is not counted
        assert stats["feedback"] == {
            "days": 30,
            "scan": {"helpful": 0, "not_helpful": 0},
            "voice": {"helpful": 0, "not_helpful": 0},
        }


def test_feedback_rate_limit():
    with voice_app() as (api, app):
        install(app, StubLlm(intent=SURE))
        owner = farmer(api)
        scan_id = own_scan(owner)
        codes = [
            owner.post(f"/api/v1/scans/{scan_id}/feedback", {"helpful": True}).status_code
            for _ in range(31)
        ]
        assert codes[:30] == [200] * 30 and codes[30] == 429


def test_voice_off_hides_turn_feedback():
    with voice_app(voice_mode="off") as (api, _app):
        owner = farmer(api, consent=False)
        r = owner.post(f"/api/v1/voice/turns/{uuid.uuid4()}/feedback", {"helpful": True})
        assert r.status_code == 404
