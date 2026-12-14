"""Does the embedder fit next to the API on a 512 MB instance? (spec 10.3, 17.4; DECISIONS D-063)

Inside the container (--measure): memory of the API alone, then with the model loaded, then after 20
searches. From the host (no argument): starts that container with the same memory limit and CPU
share as Render's free instance and writes runs/load/embedder-memory-<date>.json.
Needs the image `cropguardian-load-api`, the model files (ml/cg_ml/export/embedder.py) and Linux
wheels for requirements-embed.txt in --libs. It is a local container, not a Render measurement.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[2] if len(HERE.parents) > 2 else HERE.parent  # in the container: unused
LIMIT_MB = 512
SWITCH_MB = 420  # spec 17.4: above this, EMBEDDINGS_MODE stays keyword_only


def memory_mb(field: str) -> float:
    for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
        if line.startswith(field + ":"):
            return round(int(line.split()[1]) / 1024, 1)
    raise RuntimeError(field)


def measure() -> dict[str, float]:
    from app.main import create_app

    create_app()
    out = {"api_only_mb": memory_mb("VmRSS")}
    from app.rag.embedder import MODEL_FILE, TOKENIZER_FILE, Embedder

    started = time.perf_counter()
    model = Embedder(Path("/model") / MODEL_FILE, Path("/model") / TOKENIZER_FILE)
    out["load_s"] = round(time.perf_counter() - started, 2)
    out["with_model_mb"] = memory_mb("VmRSS")
    times = []
    for i in range(20):
        started = time.perf_counter()
        model.embed_queries([f"ধানের পাতায় বাদামি দাগ, কী করব? {i}"])
        times.append(time.perf_counter() - started)
    out["after_20_searches_mb"] = memory_mb("VmRSS")
    out["peak_mb"] = memory_mb("VmHWM")
    out["search_median_ms"] = round(sorted(times)[10] * 1000, 1)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--measure", action="store_true")
    ap.add_argument("--libs", type=Path)
    ap.add_argument("--cpus", default="0.1")  # Render free instance
    a = ap.parse_args()
    if a.measure:
        sys.stdout.write(json.dumps(measure()) + "\n")
        return 0
    if a.libs is None:
        ap.error("--libs is needed: a folder with the Linux packages of requirements-embed.txt")
    done = subprocess.run(
        [
            "docker", "run", "--rm", "--network", "none", f"--memory={LIMIT_MB}m",
            f"--memory-swap={LIMIT_MB}m", f"--cpus={a.cpus}",
            "-v", f"{(REPO / 'ml/artifacts/embedder').as_posix()}:/model:ro",
            "-v", f"{a.libs.resolve().as_posix()}:/libs:ro",
            "-v", f"{Path(__file__).resolve().as_posix()}:/measure.py:ro",
            "-e", "PYTHONPATH=/app:/libs", "cropguardian-load-api", "python", "/measure.py", "--measure",
        ],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    killed = done.returncode == 137
    if done.returncode and not killed:
        sys.stderr.write(done.stderr[-1500:])
        return 1
    numbers = {} if killed else json.loads(done.stdout.strip().splitlines()[-1])
    peak = numbers.get("peak_mb")
    report = {
        "label": "local container with the limits of a Render free instance; not measured on Render",
        "limit_mb": LIMIT_MB,
        "cpus": a.cpus,
        "out_of_memory": killed,
        **numbers,
        "switch_above_mb": SWITCH_MB,
        "decision": "hybrid fits" if peak and peak <= SWITCH_MB else "keep keyword_only",
    }
    target = REPO / "runs" / "load" / f"embedder-memory-{datetime.now(UTC).date()}.json"
    target.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(report) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
