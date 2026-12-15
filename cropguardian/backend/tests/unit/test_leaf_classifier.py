"""Shadow leaf classifier (D-066): fails off, never affects a scan, pinned to the registry file."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.ml import leaf_classifier as lc
from app.services.scans import ScanService

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _reset() -> None:
    lc.reset_for_tests()


def test_pinned_sha256_matches_the_registry_entry() -> None:
    entry = json.loads(
        (ROOT / "ml" / "registry" / "classifier-v0.json").read_text(encoding="utf-8")
    )
    assert entry["sha256"] == lc.MODEL_SHA256
    assert entry["file"] == lc.MODEL_FILE
    assert tuple(entry["classes"]) == lc.CLASSES
    assert set(lc.TO_KB) == set(lc.CLASSES)


def test_kb_mapping_only_uses_knowledge_base_codes() -> None:
    kb = json.loads((ROOT / "backend" / "app" / "data" / "kb_brri_rice.json").read_text("utf-8"))
    codes = {*kb["diseases"], "healthy"}
    assert {v for v in lc.TO_KB.values() if v} <= codes
    assert lc.TO_KB["narrow_brown_spot"] is None  # no BRRI factsheet: never mapped to a disease


def test_off_by_default_and_status_says_so() -> None:
    assert lc.get_classifier("off", "/anything") is None
    assert lc.classifier_status() == {"mode": "off", "reason": "off"}


@pytest.mark.parametrize(
    ("setup", "reason"),
    [("unset", "model_dir_unset"), ("missing", "model_missing"), ("junk", "model_sha256_mismatch")],
)
def test_shadow_fails_off_with_a_reason(tmp_path: Path, setup: str, reason: str) -> None:
    directory = "" if setup == "unset" else str(tmp_path)
    if setup == "junk":
        (tmp_path / lc.MODEL_FILE).write_bytes(b"not a model")
    assert lc.get_classifier("shadow", directory) is None
    assert lc.classifier_status() == {"mode": "off", "reason": reason}
    # the failure is remembered: no reload attempt (and no repeated log line) per scan
    assert lc.get_classifier("shadow", directory) is None


def test_missing_runtime_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / lc.MODEL_FILE).write_bytes(b"x")
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(lc.ClassifierUnavailableError) as e:
        lc.LeafClassifier(tmp_path / lc.MODEL_FILE, sha256=None)
    assert e.value.reason == "onnxruntime_missing"


def test_health_imports_without_numpy_or_onnxruntime() -> None:
    code = (
        "import sys; sys.modules['numpy'] = None; sys.modules['onnxruntime'] = None\n"
        "from app.ml import leaf_classifier\n"
        "import app.api.v1.health\n"
        "print(leaf_classifier.classifier_status()['mode'])"
    )
    out = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-c", code], capture_output=True, text=True, check=False,
        cwd=ROOT / "backend",
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "off"


class _Fixed:
    def predict(self, jpeg: bytes) -> lc.Opinion:
        assert jpeg == b"jpeg"
        return lc.Opinion("blast", "rice_blast", 0.91234)


class _Broken:
    def predict(self, jpeg: bytes) -> lc.Opinion:
        raise RuntimeError("onnx exploded")


class _Slow:
    def predict(self, jpeg: bytes) -> lc.Opinion:
        import time

        time.sleep(5)
        return lc.Opinion("healthy", "healthy", 1.0)


def _service(classifier: object | None) -> ScanService:
    svc = ScanService(None, None, 5)  # type: ignore[arg-type]
    svc.classifier = classifier  # type: ignore[assignment]
    return svc


def test_shadow_opinion_is_recorded_compactly() -> None:
    got = asyncio.run(_service(_Fixed())._shadow_opinion(b"jpeg"))
    assert got == {"model": lc.MODEL_VERSION, "label": "blast", "kb_code": "rice_blast", "p": 0.912}


@pytest.mark.parametrize("classifier", [None, _Broken(), _Slow()])
def test_shadow_failure_or_absence_never_breaks_a_scan(classifier: object | None) -> None:
    assert asyncio.run(_service(classifier)._shadow_opinion(b"jpeg")) is None


def test_the_farmer_view_never_contains_the_shadow_opinion() -> None:
    from datetime import UTC, datetime

    row = {
        "id": "00000000-0000-0000-0000-000000000001", "created_at": datetime.now(UTC),
        "status": "diagnosed", "disease": "rice_blast", "region_code": "BD-C",
        "advice": {"summary_bn": "x", "triage": {"local": {"label": "blast"}}},
    }  # fmt: skip
    view = _service(None).view(row)
    assert "triage" not in (view["advice"] or {}) and "local" not in json.dumps(view)
