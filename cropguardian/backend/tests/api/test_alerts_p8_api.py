"""Gantt P8 through the real app, Postgres RLS and Redis (DECISIONS D-055):

- simulation S1-S4: deterministic, demo tenant only, real admins refused (exit check of 24 Oct);
- drafts carry a weather band + fixed-template text; S1 gives >= 1 draft (exit check of 25 Oct);
- concurrent approvals: exactly one wins (exit check of 23 Oct);
- fan-out after approval only, once, to consenting farmers of that division (in-app);
- notifications are private; the map summary hides small counts (k-anonymity).
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from app.domain import simulation
from app.domain.alert_templates import UNVERIFIED_BN, UNVERIFIED_EN
from app.services.demo import DEMO_USERS
from tests.api.identity_support import Api, needs_services, register_farmer, sql
from tests.api.test_voice_api import voice_app

pytestmark = [pytest.mark.integration, needs_services]
SIM = "/api/v1/admin/simulations"
DEMO_FARMER = DEMO_USERS["DEMO_FARMER"][0]


@pytest.fixture(autouse=True)
def clean_demo() -> Any:
    def wipe() -> None:
        sql("DELETE FROM notifications WHERE tenant_id = 'demo'")
        sql("DELETE FROM outbreak_alerts WHERE tenant_id = 'demo'")
        sql("DELETE FROM scans WHERE tenant_id = 'demo'")
        sql("DELETE FROM consents WHERE tenant_id = 'demo' AND purpose = 'push_alerts'")

    wipe()
    yield
    wipe()


def demo(api: Api, role: str) -> Api:
    other = api.spawn()
    other.c.post("/api/v1/__test__/reset-limits")  # many demo sessions from one test address
    if role == "DEMO_ADMIN":  # hidden from the public demo; tests open it via the test router
        r = other.post("/api/v1/__test__/demo-admin-session", {})
    else:
        r = other.post("/api/v1/demo/session", {"role": role})
    assert r.status_code == 201, r.text
    other.refresh_csrf()
    return other


def run(admin: Api, scenario: str, seed: int = 42) -> dict[str, Any]:
    r = admin.post(f"{SIM}/{scenario}", {"seed": seed})
    assert r.status_code == 201, r.text
    return r.json()


def consent_push(user_id: str, granted: bool = True) -> None:
    sql(
        "INSERT INTO consents (tenant_id, user_id, purpose, granted, text_version, granted_at) "
        "VALUES ('demo', %s, 'push_alerts', %s, %s, now())",
        (user_id, granted, f"t-{uuid.uuid4().hex[:8]}"),
    )


# --- simulation ------------------------------------------------------------------------------------
def test_each_scenario_makes_exactly_its_expected_drafts():
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        listed = admin.get(SIM).json()["scenarios"]
        assert [s["code"] for s in listed] == ["S1", "S2", "S3", "S4"]
        for scenario in ("S1", "S2", "S3", "S4"):
            out = run(admin, scenario)
            expected = simulation.SCENARIOS[scenario].expected_drafts
            assert out["expected_drafts"] == expected
            assert len(out["draft_ids"]) == expected, (scenario, out)
            assert out["synthetic"] is True
            admin.delete(SIM)
        rows = sql("SELECT count(*) FROM scans WHERE tenant_id = 'demo' AND sim_run IS NOT NULL")
        assert rows == [(0,)]


def test_simulation_is_deterministic_and_labelled():
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        run(admin, "S1", seed=7)
        first = sql(
            "SELECT region_code, disease, status FROM scans WHERE sim_run = 'S1-00000007' "
            "ORDER BY idempotency_key"
        )
        assert sql(
            "SELECT bool_and(synthetic), bool_and(tenant_id = 'demo') FROM scans "
            "WHERE sim_run = 'S1-00000007'"
        ) == [(True, True)]
        assert admin.post(f"{SIM}/S1", {"seed": 7}).status_code == 409  # same run twice
        admin.delete(SIM)
        run(admin, "S1", seed=7)
        again = sql(
            "SELECT region_code, disease, status FROM scans WHERE sim_run = 'S1-00000007' "
            "ORDER BY idempotency_key"
        )
        assert first == again and len(first) == 8


def test_real_admins_farmers_and_bad_input_are_refused():
    with voice_app() as (api, _app):
        farmer = demo(api, "DEMO_FARMER")
        assert farmer.post(f"{SIM}/S1", {}).status_code == 404
        assert farmer.get(SIM).status_code == 404
        admin = demo(api, "DEMO_ADMIN")
        assert admin.post(f"{SIM}/S9", {}).status_code == 404
        assert admin.post(f"{SIM}/S1", {"seed": -1}).status_code == 422
        assert admin.post(f"{SIM}/S1", {"seed": 1, "tenant": "real"}).status_code == 422
        assert admin.get(f"{SIM}/not-a-run").status_code == 404
        assert sql(
            "SELECT count(*) FROM scans WHERE tenant_id = 'real' AND sim_run IS NOT NULL"
        ) == [(0,)]


def test_s1_draft_has_weather_band_and_checked_template_text():
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        out = run(admin, "S1")
        reviewer = demo(api, "DEMO_REVIEWER")
        alerts = reviewer.get("/api/v1/alerts").json()["alerts"]
        draft = next(a for a in alerts if a["id"] == out["draft_ids"][0])
        assert draft["status"] == "draft" and draft["synthetic"] is True
        assert draft["risk_band"] == "unknown" and draft["weather"] is None  # weather off in tests
        assert draft["message_bn"].startswith(UNVERIFIED_BN)
        assert draft["message_en"].startswith(UNVERIFIED_EN)
        assert "৫টি" in draft["message_bn"]  # 5 brown-spot reports in S1
        status = admin.get(f"{SIM}/{out['run_id']}").json()
        assert status["reports"] == 8 and status["alerts"][0]["status"] == "draft"


# --- approval, fan-out, notifications --------------------------------------------------------------
def test_approval_notifies_consenting_farmers_of_that_division_once():
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        out = run(admin, "S1")
        farmer = demo(api, "DEMO_FARMER")
        assert farmer.get("/api/v1/me/notifications").json() == {"notifications": [], "unread": 0}
        consent_push(DEMO_FARMER)
        reviewer = demo(api, "DEMO_REVIEWER")
        alert_id = out["draft_ids"][0]
        # nothing reaches a farmer while it is only a draft
        assert farmer.get("/api/v1/me/notifications").json()["unread"] == 0
        r = reviewer.post(f"/api/v1/alerts/{alert_id}/decision", {"decision": "approve"})
        assert r.status_code == 200, r.text
        assert r.json()["notified"] == 1
        got = farmer.get("/api/v1/me/notifications").json()
        assert got["unread"] == 1
        note = got["notifications"][0]
        assert note["kind"] == "outbreak_alert" and note["link"] == "/app/alerts"
        assert note["payload"]["alert_id"] == alert_id and note["payload"]["unverified"] is True
        assert note["payload"]["message_bn"].startswith(UNVERIFIED_BN)
        # read it; another user cannot
        other = demo(api, "DEMO_REVIEWER")
        assert other.post(f"/api/v1/me/notifications/{note['id']}/read").status_code == 404
        assert farmer.post(f"/api/v1/me/notifications/{note['id']}/read").status_code == 204
        assert farmer.get("/api/v1/me/notifications").json()["unread"] == 0
        # a second decision cannot re-notify (the alert is no longer a draft)
        again = reviewer.post(f"/api/v1/alerts/{alert_id}/decision", {"decision": "approve"})
        assert again.status_code == 409
        assert sql(
            "SELECT count(*) FROM notifications WHERE payload->>'alert_id' = %s", (alert_id,)
        ) == [(1,)]


def test_no_consent_or_a_rejection_means_no_notification():
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        reviewer = demo(api, "DEMO_REVIEWER")
        out = run(admin, "S3")
        consent_push(DEMO_FARMER, granted=True)
        consent_push(DEMO_FARMER, granted=False)  # the latest answer wins: withdrawn
        first, second = out["draft_ids"]
        r = reviewer.post(f"/api/v1/alerts/{first}/decision", {"decision": "approve"})
        assert r.json()["notified"] == 0
        r = reviewer.post(f"/api/v1/alerts/{second}/decision", {"decision": "reject"})
        assert r.status_code == 200 and "notified" not in r.json()
        assert sql("SELECT count(*) FROM notifications WHERE tenant_id = 'demo'") == [(0,)]


def test_ten_parallel_decisions_exactly_one_wins():
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        out = run(admin, "S1")
        alert_id = out["draft_ids"][0]
        reviewers = [demo(api, "DEMO_REVIEWER") for _ in range(10)]

        def decide(i: int) -> int:
            choice = "approve" if i % 2 == 0 else "reject"
            return (
                reviewers[i]
                .post(f"/api/v1/alerts/{alert_id}/decision", {"decision": choice})
                .status_code
            )

        with ThreadPoolExecutor(max_workers=10) as pool:
            codes = list(pool.map(decide, range(10)))
        assert sorted(codes) == [200] + [409] * 9, codes
        decided = sql(
            "SELECT count(*) FROM audit_log WHERE object_id = %s AND action LIKE 'alert.%%'",
            (alert_id,),
        )
        assert decided == [(1,)]


# --- map summary -----------------------------------------------------------------------------------
def test_map_summary_hides_small_counts_and_rounds_totals():
    with voice_app() as (api, _app):
        real = api.spawn()
        register_farmer(real)
        real_before = real.get("/api/v1/map/summary?days=7").json()
        admin = demo(api, "DEMO_ADMIN")
        run(admin, "S3")  # BD-G: 4 blast, BD-A: 3 blight, BD-H: 2 healthy
        run(admin, "S1")  # BD-C: 5 brown spot
        farmer = demo(api, "DEMO_FARMER")
        summary = farmer.get("/api/v1/map/summary?days=7").json()
        by = {d["region_code"]: d for d in summary["divisions"]}
        assert by["BD-C"]["diseases"] == {"brown_spot": 5} and by["BD-C"]["total"] == 5
        assert by["BD-G"]["diseases"] == {"rice_blast": "<5"} and by["BD-G"]["total"] == "<5"
        assert by["BD-A"]["total"] == "<5"
        assert by["BD-H"]["total"] == 0  # healthy photos are not counted as cases
        assert summary["k"] == 5 and summary["synthetic"] is True
        assert farmer.get("/api/v1/map/summary?days=3").status_code == 422
        # the real tenant's view does not move when demo data is added
        assert real.get("/api/v1/map/summary?days=7").json() == real_before


# --- push subscription --------------------------------------------------------------------------------
def test_push_is_off_without_vapid_and_refuses_foreign_endpoints_when_on(monkeypatch):
    with voice_app() as (api, app):
        farmer = demo(api, "DEMO_FARMER")
        assert farmer.get("/api/v1/push/vapid-key").json() == {"enabled": False, "public_key": None}
        sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/x1",
               "keys": {"p256dh": "B" * 40, "auth": "A" * 22}}  # fmt: skip
        assert farmer.post("/api/v1/push/subscribe", sub).status_code == 409
        notifier = app.state.container.alerts
        monkeypatch.setattr(type(notifier), "push_enabled", property(lambda self: True))
        for endpoint in ("https://evil.example/push", "http://fcm.googleapis.com/x",
                         "https://fcm.googleapis.com:8443/x", "https://u@fcm.googleapis.com/x"):  # fmt: skip
            bad = {**sub, "endpoint": endpoint}
            assert farmer.post("/api/v1/push/subscribe", bad).status_code == 422, endpoint
        assert (
            farmer.post(
                "/api/v1/push/subscribe", {**sub, "keys": {"p256dh": "<script>", "auth": "x"}}
            ).status_code
            == 422
        )
        assert farmer.post("/api/v1/push/subscribe", sub).status_code == 204
        stored = sql("SELECT endpoint_enc, keys_enc FROM push_subscriptions WHERE user_id = %s",
                     (DEMO_FARMER,))  # fmt: skip
        assert len(stored) == 1 and "fcm.googleapis.com" not in stored[0][0]  # encrypted
        assert (
            farmer.post("/api/v1/push/unsubscribe", {"endpoint": sub["endpoint"]}).status_code
            == 204
        )
        assert sql(
            "SELECT count(*) FROM push_subscriptions WHERE user_id = %s", (DEMO_FARMER,)
        ) == [(0,)]


def test_push_failures_are_counted_and_a_dead_subscription_is_removed(monkeypatch):
    import sys
    import types

    sent: list[dict[str, Any]] = []
    fake = types.ModuleType("pywebpush")

    def webpush(**kw: Any) -> None:
        sent.append(kw)
        raise RuntimeError("410 gone")

    fake.webpush = webpush  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pywebpush", fake)
    with voice_app(
        vapid_public_key="pub", vapid_private_key="priv", vapid_subject="mailto:ops@example.org"
    ) as (api, app):
        notifier = app.state.container.alerts
        assert notifier.push_enabled is True
        farmer = demo(api, "DEMO_FARMER")
        sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/x2",
               "keys": {"p256dh": "B" * 40, "auth": "A" * 22}}  # fmt: skip
        assert farmer.post("/api/v1/push/subscribe", sub).status_code == 204
        consent_push(DEMO_FARMER)
        admin, reviewer = demo(api, "DEMO_ADMIN"), demo(api, "DEMO_REVIEWER")
        for seed in (1, 2, 3):  # three approved alerts -> three failed pushes -> removed
            out = run(admin, "S1", seed=seed)
            r = reviewer.post(
                f"/api/v1/alerts/{out['draft_ids'][0]}/decision", {"decision": "approve"}
            )
            assert r.status_code == 200 and r.json()["notified"] == 1
            admin.delete(SIM)
        assert len(sent) == 3
        assert sent[0]["subscription_info"]["endpoint"] == sub["endpoint"]  # decrypted for sending
        assert "ব" in sent[0]["data"] or "সম্ভাব্য" in sent[0]["data"]
        assert sql(
            "SELECT count(*) FROM push_subscriptions WHERE user_id = %s", (DEMO_FARMER,)
        ) == [(0,)]


def test_a_subscription_the_push_service_reports_gone_is_removed_at_once(monkeypatch):
    """404/410 from the push service means the browser dropped it: no point in 3 tries."""
    import sys
    import types

    class GoneError(Exception):
        response = types.SimpleNamespace(status_code=410)

    calls: list[int] = []
    fake = types.ModuleType("pywebpush")

    def webpush(**kw: Any) -> None:
        calls.append(1)
        raise GoneError()

    fake.webpush = webpush  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pywebpush", fake)
    with voice_app(
        vapid_public_key="pub", vapid_private_key="priv", vapid_subject="mailto:ops@example.org"
    ) as (api, _app):
        farmer = demo(api, "DEMO_FARMER")
        sub = {"endpoint": "https://web.push.apple.com/x3",
               "keys": {"p256dh": "B" * 40, "auth": "A" * 22}}  # fmt: skip
        assert farmer.post("/api/v1/push/subscribe", sub).status_code == 204
        consent_push(DEMO_FARMER)
        admin, reviewer = demo(api, "DEMO_ADMIN"), demo(api, "DEMO_REVIEWER")
        out = run(admin, "S1", seed=7)
        r = reviewer.post(f"/api/v1/alerts/{out['draft_ids'][0]}/decision", {"decision": "approve"})
        assert r.status_code == 200 and r.json()["notified"] == 1
        assert calls == [1]
        assert sql(
            "SELECT count(*) FROM push_subscriptions WHERE user_id = %s", (DEMO_FARMER,)
        ) == [(0,)]


def test_stored_simulation_runs_are_capped_globally(monkeypatch):
    from app.services import simulation as sim_service

    monkeypatch.setattr(sim_service, "MAX_ACTIVE_RUNS", 2)
    with voice_app() as (api, _app):
        admin = demo(api, "DEMO_ADMIN")
        run(admin, "S4", seed=1)
        run(admin, "S4", seed=2)
        r = admin.post(f"{SIM}/S4", {"seed": 3})
        assert r.status_code == 409 and r.json()["code"] == "simulation_limit"
        assert admin.delete(SIM).status_code == 200  # clearing frees the space
        run(admin, "S4", seed=3)


def test_one_outbreak_stays_one_visible_alert_after_approval():
    """Handoff T2: photos after an approval do not re-raise the same outbreak; farmers see only
    the latest current alert per disease and division; staff keep the history."""
    with voice_app() as (api, app):
        admin, reviewer = demo(api, "DEMO_ADMIN"), demo(api, "DEMO_REVIEWER")
        first = run(admin, "S1", seed=1)["draft_ids"][0]  # 5 brown spot photos in Dhaka
        r = reviewer.post(f"/api/v1/alerts/{first}/decision", {"decision": "approve"})
        assert r.status_code == 200, r.text
        sql(  # three more brown spot photos in Dhaka, each its own demo reporter
            "INSERT INTO scans (tenant_id, user_id, idempotency_key, image_sha256, region_code, "
            "status, crop, disease, confidence_band, advice, citations, advice_source, synthetic, "
            "sim_run, created_at) SELECT tenant_id, user_id, idempotency_key || '-more', "
            "md5(idempotency_key) || md5(idempotency_key || 'x'), region_code, status, crop, "
            "disease, confidence_band, advice, citations, advice_source, synthetic, sim_run, now() "
            "FROM scans WHERE sim_run = 'S1-00000001' AND disease = 'brown_spot' "
            "ORDER BY idempotency_key LIMIT 3"
        )
        refresh = app.state.container.scans.refresh_outbreak
        assert api.shared.portal.call(refresh, "demo", "brown_spot", "BD-C") == []
        farmer = demo(api, "DEMO_FARMER")
        assert [a["id"] for a in farmer.get("/api/v1/alerts").json()["alerts"]] == [first]
        # 5 -> 13 photos is more than double: a new draft for a reviewer, never an edited alert
        second = run(admin, "S1", seed=2)["draft_ids"][0]
        assert second != first
        assert sql("SELECT case_count, status FROM outbreak_alerts WHERE id = %s", (first,)) == [
            (5, "approved")
        ]
        assert [a["id"] for a in farmer.get("/api/v1/alerts").json()["alerts"]] == [first]
        r = reviewer.post(f"/api/v1/alerts/{second}/decision", {"decision": "approve"})
        assert r.status_code == 200, r.text
        seen = farmer.get("/api/v1/alerts").json()["alerts"]
        assert [(a["id"], a["case_count"]) for a in seen] == [(second, 13)]
        staff = {a["id"] for a in reviewer.get("/api/v1/alerts").json()["alerts"]}
        assert {first, second} <= staff
        # an alert whose window ended more than 7 days ago is no longer shown to farmers
        sql(
            "UPDATE outbreak_alerts SET window_start = now() - interval '9 days', "
            "window_end = now() - interval '8 days' WHERE id = %s",
            (second,),
        )
        assert farmer.get("/api/v1/alerts").json()["alerts"] == []
