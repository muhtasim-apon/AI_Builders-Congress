"""KPI report (handoff T3 + T4). Definitions, formulas and owners: docs/kpis.md. Read-only.

Usage: KPI_DATABASE_URL=... python scripts/kpi_report.py [--tenant demo|real] [--days 30]

KPI_DATABASE_URL must be a role that reads across row-level security (the migrator or a read-only
reporting role); it is never printed. Writes ml/reports/kpi-<YYYY-MM-DD>-<tenant>.json with the
commit hash. Only counts, rates and percentiles leave the database: no user, scan id, phone or
location below the division. The demo tenant's numbers are SIMULATED / DEMO DATA, and the file
says so. Simulation-run scans (`sim_run`) are left out of the scan KPIs: they are generated, not used.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

ROOT = Path(__file__).resolve().parents[2]


def rate(part: int, whole: int) -> float | None:
    """part / whole rounded to 4 places; None (not 0) when there is nothing to divide."""
    if part < 0 or whole < 0 or part > whole:
        raise ValueError("need 0 <= part <= whole")
    return None if whole == 0 else round(part / whole, 4)


def collect(conn: psycopg.Connection[Any], tenant: str, days: int) -> dict[str, Any]:
    if tenant not in ("demo", "real"):
        raise ValueError("tenant must be demo or real")
    if not 1 <= days <= 365:
        raise ValueError("days must be 1-365")
    p = {"t": tenant, "d": days}

    def q(sql: str) -> list[tuple[Any, ...]]:
        return conn.execute(sql, p).fetchall()  # type: ignore[arg-type]

    scans = (
        "FROM scans WHERE tenant_id = %(t)s AND sim_run IS NULL "
        "AND created_at >= now() - make_interval(days => %(d)s)"
    )
    status = {s: int(n) for s, n in q("SELECT status, count(*) " + scans + " GROUP BY status")}
    total = sum(status.values())
    not_sure = status.get("not_sure", 0)
    by_reason: dict[str, dict[str, int]] = {}
    for reason, region, n in q(
        "SELECT coalesce(reason, 'unrecorded'), region_code, count(*) "
        + scans
        + " AND status = 'not_sure' GROUP BY 1, 2 ORDER BY 1, 2"
    ):
        by_reason.setdefault(reason, {})[region] = int(n)
    p50, p95, timed = q(
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms), "
        "percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms), count(latency_ms) "
        + scans
        + " AND latency_ms IS NOT NULL"
    )[0]
    sources = {s: int(n) for s, n in q("SELECT advice_source, count(*) " + scans + " GROUP BY 1")}
    helpful, rated = q(
        "SELECT count(*) FILTER (WHERE helpful), count(*) FROM advice_feedback "
        "WHERE tenant_id = %(t)s AND created_at >= now() - make_interval(days => %(d)s)"
    )[0]
    alerts = {
        s: int(n)
        for s, n in q(
            "SELECT status, count(*) FROM outbreak_alerts WHERE tenant_id = %(t)s "
            "AND created_at >= now() - make_interval(days => %(d)s) GROUP BY 1"
        )
    }
    decide_p50, decided = q(
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM decided_at - "
        "created_at)), count(decided_at) FROM outbreak_alerts WHERE tenant_id = %(t)s "
        "AND created_at >= now() - make_interval(days => %(d)s) AND decided_at IS NOT NULL"
    )[0]
    return {
        "tenant": tenant,
        "days": days,
        "synthetic": tenant == "demo",
        "label": "SIMULATED / DEMO DATA" if tenant == "demo" else "real tenant",
        "scans": {"total": total, "by_status": status},
        "abstain_rate": rate(not_sure, total),
        "not_sure_by_reason_and_division": by_reason,
        "latency_ms": {
            "p50": None if p50 is None else round(float(p50)),
            "p95": None if p95 is None else round(float(p95)),
            "n": int(timed),
        },
        "advice_source": sources,
        "helpful_rate": rate(int(helpful), int(rated)),
        "feedback_n": int(rated),
        "alerts": {
            "drafted": sum(alerts.values()),
            "by_status": alerts,
            "decision_time_p50_s": None if decide_p50 is None else round(float(decide_p50)),
            "decided_n": int(decided),
        },
        "note": (
            "Counts of app outputs, not confirmed field cases. Simulation-run scans are excluded "
            "from scan KPIs; alerts include those raised by simulations."
        ),
    }


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tenant", default="demo", choices=("demo", "real"))
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    url = os.environ.get("KPI_DATABASE_URL")
    if not url:
        sys.stderr.write("kpi_report: set KPI_DATABASE_URL (never passed on the command line)\n")
        return 2
    with psycopg.connect(url) as conn:
        conn.read_only = True
        report = collect(conn, args.tenant, args.days)
    now = datetime.now(UTC)
    report = {"generated_at": now.isoformat(timespec="seconds"), "commit": commit(), **report}
    out = args.out or ROOT / "ml" / "reports" / f"kpi-{now:%Y-%m-%d}-{args.tenant}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(
        f"kpi_report: wrote {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
