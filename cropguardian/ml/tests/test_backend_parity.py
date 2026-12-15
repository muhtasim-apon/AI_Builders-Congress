"""The API's copy of the preprocessing (backend/app/ml/leaf_classifier.py) must equal the training
code's eval view bit for bit, or the served model sees different inputs from the evaluated one."""

import importlib.util
import io
import sys
import types
from pathlib import Path

import numpy as np
from PIL import Image

from cg_ml.export.classifier import PARITY_AGREEMENT  # noqa: F401  (module imports cleanly)
from cg_ml.train.preprocess import eval_view

BACKEND_MODULE = (
    Path(__file__).resolve().parents[2] / "backend" / "app" / "ml" / "leaf_classifier.py"
)
REGISTRY = Path(__file__).resolve().parents[1] / "registry" / "classifier-v0.json"


def _backend():
    sys.modules.setdefault("structlog", types.SimpleNamespace(get_logger=lambda *_: None))
    spec = importlib.util.spec_from_file_location("backend_leaf_classifier", BACKEND_MODULE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return mod


def test_backend_preprocess_equals_training_eval_view():
    backend = _backend()
    rng = np.random.default_rng(0)
    for size in ((300, 300), (1024, 768), (640, 1024)):
        img = Image.fromarray(rng.integers(0, 256, (size[1], size[0], 3), dtype=np.uint8))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        jpeg = buf.getvalue()
        with Image.open(io.BytesIO(jpeg)) as decoded:
            expected = eval_view(decoded)
        np.testing.assert_array_equal(backend.preprocess(jpeg)[0], expected)


def test_backend_classes_match_training_labels():
    import yaml

    labels = yaml.safe_load(
        (Path(__file__).resolve().parents[1] / "configs" / "labels.yaml").read_text()
    )
    assert tuple(c["code"] for c in labels["classes"]) == _backend().CLASSES
