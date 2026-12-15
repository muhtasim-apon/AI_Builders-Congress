import numpy as np
import pytest

from cg_ml.export.classifier import folded_linear, parity
from cg_ml.train.pipeline import fit_head, logits_of, select


def res(name, f1, lo, ece):
    return {"backbone": name, "val": {"macro_f1": [f1, lo, f1 + 0.02], "ece_after_T": ece}}


def test_select_takes_clear_leader_even_if_worse_calibrated():
    chosen = select(
        [res("efficientnet_b0", 0.90, 0.88, 0.09), res("mobilenet_v3_large", 0.80, 0.78, 0.01)]
    )
    assert chosen["backbone"] == "efficientnet_b0"


def test_select_breaks_near_ties_by_ece_then_size():
    a = res("efficientnet_b0", 0.90, 0.86, 0.05)
    b = res("mobilenet_v3_large", 0.87, 0.85, 0.03)  # inside a's CI, better calibrated
    assert select([a, b])["backbone"] == "mobilenet_v3_large"
    c = res("mobilenet_v3_large", 0.87, 0.85, 0.05)  # same ECE: smaller model wins
    assert select([a, c])["backbone"] == "mobilenet_v3_large"


def test_folded_linear_reproduces_scaled_head_exactly():
    rng = np.random.default_rng(0)
    x = rng.normal(3, 2, size=(300, 12)).astype(np.float32)
    x[:, 5] = 1.0  # constant feature: scaler scale_ is 1 there, must not divide by zero
    y = (x[:, 0] + x[:, 1] > 6).astype(np.int64) + (x[:, 2] > 4)
    head = fit_head(x, y, 1.0)
    w, b = folded_linear(head, 2.0)
    np.testing.assert_allclose(x @ w.T + b, logits_of(head, x) / 2.0, rtol=1e-4, atol=1e-4)


def test_parity_gate():
    y = np.array([0, 1, 1, 0])
    ref = np.array([[2.0, 0], [0, 2], [0, 2], [2, 0]], dtype=np.float32)
    assert parity(y, ref, ref + 0.01, 2)["passes"]
    flipped = ref.copy()
    flipped[1] = [2, 0]
    out = parity(y, ref, flipped, 2)
    assert not out["passes"] and out["top1_agreement"] == pytest.approx(0.75)
