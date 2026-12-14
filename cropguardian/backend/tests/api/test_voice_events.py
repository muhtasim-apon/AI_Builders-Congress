"""Server-Sent Events for voice turns (Gantt P6 exit check "SSE auth/origin/limits"; D-054)."""

from __future__ import annotations

import pytest
from redis import Redis as SyncRedis

from tests.api.identity_support import REDIS_URL, needs_services
from tests.api.test_voice_api import StubLlm, farmer, install, result, start, turn, voice_app

pytestmark = [pytest.mark.integration, needs_services]


def events_path(turn_id: str) -> str:
    return f"/api/v1/voice/turns/{turn_id}/events"


def test_a_finished_turn_streams_its_view_once_then_closes():
    with voice_app() as (api, app):
        install(app, StubLlm())
        owner = farmer(api)
        conv = start(owner)
        done = result(owner, app, turn(owner, conv["id"], text="পাতায় দাগ"))
        r = owner.c.get(events_path(done["id"]))
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["x-accel-buffering"] == "no"
        frames = [f for f in r.text.split("\n\n") if f.strip()]
        assert len(frames) == 1 and frames[0].startswith("id: 1\nevent: status\ndata: ")
        assert '"status":"done"' in frames[0] and done["id"] in frames[0]


def test_another_farmer_and_a_bad_id_get_404_before_any_stream():
    with voice_app() as (api, app):
        install(app, StubLlm())
        owner, stranger = farmer(api), farmer(api)
        conv = start(owner)
        done = result(owner, app, turn(owner, conv["id"], text="পাতায় দাগ"))
        assert stranger.c.get(events_path(done["id"])).status_code == 404
        assert owner.c.get(events_path("not-a-uuid")).status_code == 404
        anonymous = api.spawn()
        assert anonymous.c.get(events_path(done["id"])).status_code == 401


def test_a_foreign_origin_is_refused():
    with voice_app() as (api, app):
        install(app, StubLlm())
        owner = farmer(api)
        conv = start(owner)
        done = result(owner, app, turn(owner, conv["id"], text="পাতায় দাগ"))
        r = owner.c.get(events_path(done["id"]), headers={"Origin": "https://evil.example"})
        assert r.status_code == 403 and r.json()["code"] == "origin_not_allowed"
        r = owner.c.get(events_path(done["id"]), headers={"Origin": "null"})
        assert r.status_code == 403


def test_a_fourth_open_stream_is_refused_and_slots_are_released():
    with voice_app() as (api, app):
        install(app, StubLlm())
        owner = farmer(api)
        conv = start(owner)
        done = result(owner, app, turn(owner, conv["id"], text="পাতায় দাগ"))
        user_id = owner.get("/api/v1/me").json()["id"]
        redis = SyncRedis.from_url(REDIS_URL)
        try:
            redis.set(f"cg:sse:{user_id}", 3)  # three streams already open
            r = owner.c.get(events_path(done["id"]))
            assert r.status_code == 429 and r.json()["code"] == "rate_limited"
            assert int(redis.get(f"cg:sse:{user_id}")) == 3  # the refused one gave its slot back
            redis.set(f"cg:sse:{user_id}", 0)
            assert owner.c.get(events_path(done["id"])).status_code == 200
            assert int(redis.get(f"cg:sse:{user_id}")) == 0  # released when the stream ended
        finally:
            redis.close()


def test_voice_off_hides_the_stream():
    with voice_app(voice_mode="off") as (api, _app):
        owner = farmer(api, consent=False)
        r = owner.c.get(events_path("00000000-0000-4000-8000-000000000000"))
        assert r.status_code == 404
