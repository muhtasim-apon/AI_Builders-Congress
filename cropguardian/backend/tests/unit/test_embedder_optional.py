"""The API must start and /health must answer without the embedding packages (keyword_only)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_status_and_health_import_work_without_numpy_or_onnxruntime():
    """The production image has neither while keyword_only (bug found before the 19 Oct push)."""
    code = (
        "import sys; sys.modules['numpy'] = None; sys.modules['onnxruntime'] = None; "
        "sys.modules['tokenizers'] = None\n"
        "from app.rag import embedder\n"
        "import app.api.v1.health\n"
        "print(embedder.embedder_status())"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-c", code], capture_output=True, text=True, check=False,
        cwd=ROOT / "backend",
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "not_loaded"
