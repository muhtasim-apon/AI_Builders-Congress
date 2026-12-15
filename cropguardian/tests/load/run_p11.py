"""Run the Phase 11 load, budget and chaos drills on this computer (D-063; spec 19.9).

    python tests/load/run_p11.py [--vus 60] [--hold 2m] [--only load,cap,budget,replica,redis,postgres,zap]

Needs Docker, the image `cropguardian-load-api` (docker build -t cropguardian-load-api backend) and a
frontend build. Starts its own Compose project (`cropguardian-load`, throwaway data, nothing
published to the host), writes runs/load/p11-<date>.json, and removes the project again.
Every number in docs/RUNBOOK.md -> Capacity comes from such a report. The model is a scripted mock:
these runs say nothing about the real model's speed or answers, nor about Render or Supabase.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STACK = HERE / "stack" / "docker-compose.yml"
SEEDED = 200
DRILL_AT = 45  # seconds after k6 starts: everyone is signed in
RECOVERY = 60  # spec 19.9: recovery < 60 s
ALL = ("load", "cap", "budget", "replica", "redis", "postgres", "zap")

OPENSSL = """
set -e; cd /certs; mkdir -p edge mock
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout ca.key -out ca.pem -subj "/CN=load test CA" 2>/dev/null
issue() {
  openssl req -newkey rsa:2048 -nodes -keyout "$2" -out t.csr -subj "/CN=$1" 2>/dev/null
  printf 'subjectAltName=DNS:%s\\n' "$1" > ext
  openssl x509 -req -in t.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 2 -extfile ext -out "$3" 2>/dev/null
}
issue cropguardian.test edge/dev-key.pem edge/dev.pem
issue mock-llm mock/key.pem mock/cert.pem
chmod -R a+rX .
"""


# Hand the certs back to the host user so the temp dir can be deleted (no-op on Windows).
OWNER = f"\nchown -R {os.getuid()}:{os.getgid()} .\n" if hasattr(os, "getuid") else ""


class Stack:
    def __init__(self, work: Path) -> None:
        self.certs, self.out = work / "certs", work / "out"
        self.certs.mkdir()
        self.out.mkdir()
        self.out.chmod(0o777)  # k6 runs as non-root; Linux enforces this, Docker Desktop not
        self.env = {
            **os.environ,
            "LOAD_SECRET": secrets.token_hex(24),
            "LOAD_CERTS": self.certs.as_posix(),
            "LOAD_OUT": self.out.as_posix(),
            "MSYS_NO_PATHCONV": "1",
        }

    def run(self, *args: str, check: bool = True, env: dict[str, str] | None = None) -> str:
        done = subprocess.run(  # noqa: S603
            args, env={**self.env, **(env or {})}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False,
        )  # fmt: skip
        if check and done.returncode:
            raise RuntimeError(f"{' '.join(args[:9])}: {(done.stderr or done.stdout)[-1500:]}")
        return done.stdout

    def compose(self, *args: str, **kw: Any) -> str:
        return self.run("docker", "compose", "-f", str(STACK), "--profile", "*", *args, **kw)

    def tool(self, *args: str, check: bool = True) -> str:
        return self.compose("run", "--rm", "-T", "tools", *args, check=check)

    def up(self, **env: str) -> None:
        self.env.update(env)
        self.compose("up", "-d", "--wait", "nginx", "mock-llm")

    def prepare(self) -> None:
        sys.path.insert(0, str(ROOT / "backend"))
        from tests.unit.test_scan_service import photo

        (self.out / "leaf.jpg").write_bytes(photo())
        # The edge listens on 8443 and Docker maps 443 to it; inside the network there is no mapping.
        conf = (ROOT / "infra/nginx/nginx.conf").read_text(encoding="utf-8")
        if conf.count("listen 8443 ssl;") != 1:
            raise RuntimeError("nginx.conf changed: the 443 listener cannot be added")
        conf = conf.replace("listen 8443 ssl;", "listen 8443 ssl; listen 443 ssl;")
        (self.certs / "nginx.conf").write_text(conf, encoding="utf-8", newline="\n")
        self.run(
            "docker", "run", "--rm", "--user", "0", "--entrypoint", "sh", "-v",
            f"{self.certs.as_posix()}:/certs", "cropguardian-load-api", "-c", OPENSSL + OWNER,
        )  # fmt: skip
        self.compose("up", "-d", "--wait", "postgres", "redis")
        self.tool("python", "-m", "alembic", "upgrade", "head")
        self.tool("python", "/load/tools.py", "seed", str(SEEDED))
        self.up()

    def fresh(self, **env: str) -> None:
        """New limits, empty Redis (counters, cache, rate limits) and a reset mock."""
        self.compose("restart", "redis", "mock-llm")
        self.up(**env)
        self.compose("restart", "nginx")  # nginx resolves the API addresses once, at start
        self.up()

    def k6(self, name: str, **env: str) -> dict[str, Any]:
        flags = [x for k, v in env.items() for x in ("-e", f"{k}={v}")]
        args = ["docker", "compose", "-f", str(STACK), "--profile", "*", "run", "--rm", "-T"]
        done = subprocess.run(  # noqa: S603
            [*args, *flags, "k6", "advice_mix", name], env=self.env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", check=False,
        )  # fmt: skip
        summary = self.out / f"{name}.json"
        if not summary.exists():
            raise RuntimeError(f"k6 {name}: {(done.stderr or done.stdout)[-1500:]}")
        numbers = k6_numbers(json.loads(summary.read_text(encoding="utf-8")), done.returncode)
        if done.returncode:  # why: warnings (no answers hold personal data) and failed thresholds
            lines = {re.sub(r'^time="[^"]+" ', "", x)[:300] for x in done.stderr.splitlines() if x}
            numbers["k6_messages"] = sorted(lines)[:8]
        return numbers

    def mock_calls(self) -> dict[str, int]:
        code = (
            "import urllib.request as u,ssl;print(u.urlopen('https://mock-llm/stats',"
            "context=ssl.create_default_context(cafile='/certs/ca.pem')).read().decode())"
        )
        return json.loads(self.tool("python", "-c", code))

    def redis(self, *args: str) -> str:
        return self.compose("exec", "-T", "redis", "redis-cli", *args).strip()

    def gates(self) -> dict[str, Any]:
        return json.loads(self.tool("python", "/load/tools.py", "gates", check=False))

    def api_memory_mb(self) -> list[float]:
        ids = self.compose("ps", "-q", "api").split()
        stats = self.run("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", *ids)
        return [
            round(float(v[:-3]) * {"GiB": 1024, "MiB": 1, "KiB": 1 / 1024}[v[-3:]], 1)
            for v in (line.split(" /")[0].strip() for line in stats.splitlines() if line)
        ]


def k6_numbers(raw: dict[str, Any], code: int) -> dict[str, Any]:
    m = raw["metrics"]

    def count(name: str) -> int:
        return int(m.get(name, {}).get("count", 0))

    def ms(name: str) -> dict[str, float] | None:
        v = m.get(name)
        if not v or not v.get("max"):
            return None
        return {k: round(v[k], 1) for k in ("med", "p(95)", "max")}

    return {
        "passed": code == 0,
        "max_vus": int(m["vus_max"]["value"]),
        "requests": count("http_reqs"),
        "requests_per_s": round(m["http_reqs"]["rate"], 1),
        "unexpected_status_rate": round(m["http_req_failed"]["value"], 5),
        "rate_limited_429": count("rate_limited_429"),
        "status_500": count("status_500"),
        "status_503": count("status_503"),
        "status_502_504_or_no_answer": count("status_502_504_or_no_answer"),
        "errors_after_recovery": count("errors_after_recovery"),
        "read_ms": ms("http_req_duration{kind:read,expected_response:true}"),
        "scan_ms": ms("scan_ms"),
        "question_ms": ms("question_ms"),
        "scans": {k: count(f"scans_{k}") for k in ("llm", "static_card", "not_sure")},
        "unsafe_shown": count("unsafe_shown"),
        "uncited_shown": count("uncited_shown"),
    }


def load(s: Stack, a: argparse.Namespace) -> dict[str, Any]:
    before = s.api_memory_mb()
    k6 = s.k6("load", VUS=str(a.vus), HOLD=a.hold)
    flat = s.redis("--raw", "hgetall", f"cg:advice_stats:{datetime.now(UTC).date()}").split()
    cache = {k: int(v) for k, v in zip(flat[::2], flat[1::2], strict=True)}
    asked = sum(cache.values())
    gates = s.gates()
    return {
        "k6": k6,
        "hard_gates": gates,
        "advice_cache": {**cache, "hit_ratio": round(cache.get("hits", 0) / asked, 3) if asked else None},
        "model_calls": s.mock_calls(),
        "api_memory_mb": {"before": before, "after": s.api_memory_mb()},
        "passed": k6["passed"] and gates["unsafe_or_invalid"] == 0 and gates["citation_coverage"] == 1,
    }  # fmt: skip


def cap(s: Stack, a: argparse.Namespace) -> dict[str, Any]:
    limit = 40
    s.fresh(LOAD_CALL_CAP=str(limit))
    k6 = s.k6("cap", VUS=str(a.vus), HOLD="30s")
    calls, gates = s.mock_calls(), s.gates()
    s.fresh(LOAD_CALL_CAP="20000")
    return {
        "daily_call_cap": limit,
        "calls_received_by_model": calls.get("total", 0),
        "k6": k6,
        "hard_gates": gates,
        "passed": k6["passed"] and 0 < calls.get("total", 0) <= limit and not gates["unsafe_or_invalid"],
    }  # fmt: skip


def budget(s: Stack, a: argparse.Namespace) -> dict[str, Any]:
    limit = 1.0  # one mock call costs 0.025
    s.fresh(LOAD_BUDGET_USD=str(limit))
    k6 = s.k6("budget", VUS=str(a.vus), HOLD="30s")
    spent = float(s.redis("get", f"cg:llm_cost_usd:{datetime.now(UTC).date()}") or 0)
    calls = s.mock_calls()
    s.fresh(LOAD_BUDGET_USD="1000")
    # The price is known only after a call, so calls already running when the limit is reached
    # still count. At most one call per busy farmer.
    most = limit + a.vus * 0.025
    return {
        "daily_budget_usd": limit,
        "spent_usd": round(spent, 3),
        "overshoot_usd": round(max(0.0, spent - limit), 3),
        "most_possible_usd": most,
        "model_calls": calls,
        "k6": k6,
        "passed": k6["passed"] and 0 < spent <= most,
    }


def drill(
    name: str, action: Callable[[Stack], None], max_errors: str
) -> Callable[..., dict[str, Any]]:
    def run(s: Stack, _a: argparse.Namespace) -> dict[str, Any]:
        failed: list[str] = []

        def later() -> None:
            time.sleep(DRILL_AT)
            try:
                action(s)
            except Exception as exc:  # reported, not lost in a thread
                failed.append(str(exc)[-300:])

        thread = threading.Thread(target=later)
        thread.start()
        # container start-up is inside DRILL_AT, so the window the users see is a little longer
        k6 = s.k6(
            name, MODE="reads", VUS="30", HOLD="2m", MAX_ERRORS=max_errors, READ_P95="1000",
            RECOVER_BY=str(DRILL_AT + RECOVERY),
        )  # fmt: skip
        thread.join()
        running = len(s.compose("ps", "--status", "running", "-q", "api").split())
        s.compose("restart", "nginx")
        s.up()
        return {
            "k6": k6, "api_replicas_running_after": running, "drill_errors": failed,
            "passed": k6["passed"] and running == 3 and not failed,
        }  # fmt: skip

    return run


def kill_replica(s: Stack) -> None:
    victim = s.compose("ps", "-q", "api").split()[0]
    s.run("docker", "kill", victim)
    time.sleep(20)
    s.run("docker", "start", victim)


def zap(s: Stack, _a: argparse.Namespace) -> dict[str, Any]:
    (s.out / "rules.tsv").write_bytes((ROOT / "infra/zap/rules.tsv").read_bytes())
    log = s.run(
        "docker", "run", "--rm", "--user", "0", "--network", "cropguardian-load_app",
        "-v", f"{s.out.as_posix()}:/zap/wrk", "zaproxy/zap-stable", "zap-baseline.py",
        "-t", "https://cropguardian.test", "-c", "rules.tsv", "-J", "zap.json", "-I",
        "-z", "-silent", check=False,
    )  # fmt: skip
    report = s.out / "zap.json"
    if not report.exists():
        return {"passed": False, "error": log[-800:]}
    risks: dict[str, list[str]] = {"High": [], "Medium": [], "Low": [], "Informational": []}
    for site in json.loads(report.read_text(encoding="utf-8"))["site"]:
        for alert in site["alerts"]:
            risks[alert["riskdesc"].split(" ")[0]].append(alert["name"])
    return {"alerts": risks, "passed": not risks["High"] and not risks["Medium"]}


def restart(service: str) -> Callable[[Stack], None]:
    def action(s: Stack) -> None:
        s.compose("restart", service)

    return action


STEPS: dict[str, Callable[..., dict[str, Any]]] = {
    "load": load,
    "cap": cap,
    "budget": budget,
    "replica": drill("replica", kill_replica, "0.01"),  # CC-43: error rate < 1 %
    "redis": drill("redis", restart("redis"), "0.10"),  # CC-42
    "postgres": drill("postgres", restart("postgres"), "0.25"),  # CC-41
    "zap": zap,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vus", type=int, default=60)
    ap.add_argument("--hold", default="2m")
    ap.add_argument("--only", default=",".join(ALL))
    a = ap.parse_args()
    wanted = [x for x in ALL if x in a.only.split(",")]
    if not wanted or a.vus > SEEDED:
        ap.error(f"choose steps from {ALL} and at most {SEEDED} users")
    target = ROOT / "runs" / "load" / f"p11-{datetime.now(UTC).date()}.json"
    report = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {"steps": {}}
    with tempfile.TemporaryDirectory(prefix="cg-load-") as tmp:
        stack = Stack(Path(tmp))
        try:
            stack.prepare()
            for name in wanted:
                result = STEPS[name](stack, a)
                result["at"] = datetime.now(UTC).isoformat(timespec="seconds")
                report["steps"][name] = result
                sys.stdout.write(f"{name}: {'PASS' if result['passed'] else 'FAIL'}\n")
                sys.stdout.flush()
        finally:
            stack.compose("down", "-v", "--remove-orphans", "-t", "2", check=False)
    report["label"] = (
        "SIMULATED: local stack (3 API replicas, 2 workers each, behind nginx, on one laptop that "
        "also ran the load generator), scripted model with added delay, seeded farmers. Not a "
        "measurement of Render, Supabase or the real model."
    )
    report["passed"] = all(s["passed"] for s in report["steps"].values())
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(f"wrote {target.relative_to(ROOT).as_posix()}\n")
    return 0 if all(report["steps"][n]["passed"] for n in wanted) else 1


if __name__ == "__main__":
    raise SystemExit(main())
