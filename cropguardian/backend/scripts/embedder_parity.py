"""Embedder parity (spec 10.3): int8 ONNX vs the fp32 reference on 50 sentences, cosine >= 0.99.

    python scripts/embedder_parity.py [--model-dir ../ml/artifacts/embedder] [--write]

Sentences: the 39 KB passages (Bangla, D-033 transcription) + 11 farmer-style queries built from
the KB disease names (Bangla, English and mixed). `--write` records the result in
`runs/eval/embedder-parity-<date>.json` with the commit hash (honesty rule: numbers come only
from this script). Exit 1 when any sentence is below the threshold.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.rag.embedder import Embedder  # noqa: E402

ROOT = BACKEND.parent
DEFAULT_DIR = ROOT / "ml" / "artifacts" / "embedder"
MANIFEST = ROOT / "ml" / "registry" / "embedder-e5-small.json"
KB_FILE = BACKEND / "app" / "data" / "kb_brri_rice.json"
THRESHOLD = 0.99


def sentences() -> list[tuple[str, str]]:
    """(kind, text) x 50: 39 passages + 11 queries."""
    kb = json.loads(KB_FILE.read_text(encoding="utf-8"))
    out = [("passage", c["text"]) for c in kb["chunks"]]
    names = kb["diseases"]
    queries = [
        f"{names['rice_blast']['bn']} হলে কী করব?",
        f"{names['bacterial_leaf_blight']['bn']} এর লক্ষণ কী?",
        f"{names['brown_spot']['bn']} দমন ব্যবস্থাপনা",
        f"{names['tungro']['bn']} কেন হয়?",
        "পাতার আগা হলুদ হয়ে শুকিয়ে যাচ্ছে",
        "ধানের খোলে দাগ, কী করব",
        f"How to manage {names['sheath_blight']['en'].lower()} in rice?",
        f"{names['ufra']['en']} symptoms in Boro rice",
        "amar dhaner patay badami dag, ki korbo?",
        "ধান গাছ বেঁটে হয়ে যাচ্ছে, leaf yellow",
        "শীষ সাদা হয়ে চিটা হচ্ছে",
    ]
    out += [("query", q) for q in queries]
    assert len(out) == 50, len(out)
    return out


def _git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            check=False,
            cwd=ROOT,
        ).stdout.strip()
    except OSError:
        return ""


def run(model_dir: Path) -> dict[str, Any]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    tok = model_dir / "tokenizer.json"
    int8 = Embedder(model_dir / "model.int8.onnx", tok)
    fp32 = Embedder(
        model_dir / "model.fp32.onnx", tok, model_sha256=manifest["model.fp32.onnx"]["sha256"]
    )
    rows = sentences()
    cosines = []
    for kind, text in rows:
        if kind == "query":
            a, b = int8.embed_queries([text])[0], fp32.embed_queries([text])[0]
        else:
            a, b = int8.embed_passages([text])[0], fp32.embed_passages([text])[0]
        cosines.append(float(np.dot(a, b)))  # both L2-normalised
    commit = _git("rev-parse", "HEAD") or "unknown"
    if _git("status", "--porcelain", "--", "backend/app/rag", "ml/cg_ml/export"):
        commit += "+uncommitted"  # the code measured is not exactly that commit
    return {
        "measured_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "commit": commit,
        "model_int8_sha256": manifest["model.int8.onnx"]["sha256"],
        "reference": "fp32 ONNX export of intfloat/multilingual-e5-small (publisher's file)",
        "sentences": len(rows),
        "threshold": THRESHOLD,
        "min_cosine": round(min(cosines), 5),
        "mean_cosine": round(sum(cosines) / len(cosines), 5),
        "below_threshold": sum(1 for c in cosines if c < THRESHOLD),
        "passed": min(cosines) >= THRESHOLD,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = run(args.model_dir)
    text = json.dumps(result, indent=1)
    sys.stdout.write(text + "\n")
    if args.write:
        out = ROOT / "runs" / "eval" / f"embedder-parity-{result['measured_at'][:10]}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
