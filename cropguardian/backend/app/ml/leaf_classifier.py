"""Local rice-leaf classifier (ONNX, CPU), used as a SHADOW second opinion only (DECISIONS D-066).

The model is trained by `python -m cg_ml model train` (ml/); its card is
docs/ai/model-cards/disease-classifier.md and its registry entry ml/registry/classifier-v0.json.

Shadow means: for every scan the vision model already diagnoses, this model's top class and
probability are stored in the scan's staff-only triage record, so the team can measure how often
the two agree on real farmer photos. It NEVER changes what a farmer sees, because it was evaluated
only on two public datasets and does not reject non-rice photos (no out-of-distribution set).

Fail closed for answers, open for availability (same as app/rag/embedder.py): a missing, swapped
(SHA-256 mismatch) or unloadable model, or missing numpy/onnxruntime, turns the shadow off with a
logged reason; the scan pipeline is unaffected.
"""

from __future__ import annotations

import hashlib
import io
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger(__name__)

MODEL_FILE = "classifier.fp32.onnx"  # int8 failed the parity gate (D-066)
# Same as ml/registry/classifier-v0.json (tests/unit/test_leaf_classifier.py keeps them in sync).
MODEL_SHA256 = "2959b967c6deeae61315435fa1a33ec9a07154ab6bd4f5911a4d39104a126e74"
MODEL_VERSION = "leaf-classifier-0.1.0"
CLASSES = (
    "healthy",
    "bacterial_leaf_blight",
    "brown_spot",
    "narrow_brown_spot",
    "blast",
    "sheath_blight",
    "tungro",
)
# training label -> knowledge-base disease code; narrow brown spot has no BRRI factsheet in the KB
TO_KB = {
    "healthy": "healthy",
    "bacterial_leaf_blight": "bacterial_leaf_blight",
    "brown_spot": "brown_spot",
    "narrow_brown_spot": None,
    "blast": "rice_blast",
    "sheath_blight": "sheath_blight",
    "tungro": "tungro",
}
SIZE, RESIZE = 224, 256
_MEAN = (0.485, 0.456, 0.406)
_STD = (0.229, 0.224, 0.225)


class ClassifierUnavailableError(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Opinion:
    label: str  # training label
    kb_code: str | None  # None when the label has no KB disease
    probability: float  # temperature-calibrated softmax of the top class

    def record(self) -> dict[str, Any]:
        return {
            "model": MODEL_VERSION,
            "label": self.label,
            "kb_code": self.kb_code,
            "p": round(self.probability, 3),
        }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def preprocess(jpeg: bytes) -> Any:
    """Same as ml/cg_ml/train/preprocess.eval_view: short side 256, centre crop 224, ImageNet
    mean/std (ml/tests/test_backend_parity.py checks they agree bit for bit)."""
    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(jpeg)) as im:
        img = im.convert("RGB")
    w, h = img.size
    scale = RESIZE / min(w, h)
    img = img.resize(
        (max(RESIZE, round(w * scale)), max(RESIZE, round(h * scale))), Image.Resampling.BILINEAR
    )
    w, h = img.size
    left, top = (w - SIZE) // 2, (h - SIZE) // 2
    img = img.crop((left, top, left + SIZE, top + SIZE))
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - np.array(_MEAN, dtype=np.float32)) / np.array(_STD, dtype=np.float32)
    return np.ascontiguousarray(arr.transpose(2, 0, 1)[None])


class LeafClassifier:
    def __init__(self, model_path: Path, *, sha256: str | None = MODEL_SHA256, threads: int = 1):
        if not model_path.is_file():
            raise ClassifierUnavailableError("model_missing")
        if sha256 is not None and _sha256(model_path) != sha256:
            raise ClassifierUnavailableError("model_sha256_mismatch")
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise ClassifierUnavailableError("onnxruntime_missing") from exc
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        try:
            self._session = ort.InferenceSession(
                str(model_path), opts, providers=["CPUExecutionProvider"]
            )
        except Exception as exc:  # corrupt file, out of memory, ...
            raise ClassifierUnavailableError("model_load_failed") from exc
        self._lock = threading.Lock()  # one inference at a time on the small instance

    def predict(self, jpeg: bytes) -> Opinion:
        import numpy as np

        x = preprocess(jpeg)
        with self._lock:
            logits = self._session.run(["logits"], {"image": x})[0][0].astype(np.float64)
        z = np.exp(logits - logits.max())
        p = z / z.sum()
        top = int(p.argmax())
        label = CLASSES[top]
        return Opinion(label, TO_KB[label], float(p[top]))


_state: dict[str, Any] = {"model": None, "reason": "off"}
_init_lock = threading.Lock()


def get_classifier(mode: str, model_dir: str) -> LeafClassifier | None:
    """The shared classifier, or None (reason kept for /health). Loaded once."""
    if mode != "shadow":
        _state.update(model=None, reason="off")
        return None
    with _init_lock:
        if _state["model"] is None and _state["reason"] in ("off", "not_loaded"):
            try:
                if not model_dir:
                    raise ClassifierUnavailableError("model_dir_unset")
                _state.update(model=LeafClassifier(Path(model_dir) / MODEL_FILE), reason="ok")
            except ClassifierUnavailableError as exc:
                _state.update(model=None, reason=exc.reason)
                log.warning("leaf_classifier_unavailable", reason=exc.reason)
        return _state["model"]  # type: ignore[no-any-return]


def classifier_status() -> dict[str, str]:
    return {"mode": "shadow" if _state["reason"] == "ok" else "off", "reason": _state["reason"]}


def reset_for_tests() -> None:
    _state.update(model=None, reason="off")
