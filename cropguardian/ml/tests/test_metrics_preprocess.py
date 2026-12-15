import numpy as np
import pytest
from PIL import Image

from cg_ml.train import metrics as m
from cg_ml.train.preprocess import SIZE, eval_view, to_array, train_view


def test_confusion_and_per_class_match_hand_counts():
    y = np.array([0, 0, 1, 1, 2])
    pred = np.array([0, 1, 1, 1, 0])
    assert m.confusion(y, pred, 3).tolist() == [[1, 1, 0], [0, 2, 0], [1, 0, 0]]
    pc = m.per_class(y, pred, 3)
    assert pc["recall"].tolist() == [0.5, 1.0, 0.0]
    assert pc["precision"][1] == pytest.approx(2 / 3)
    assert m.macro_f1(y, pred, 3) == pytest.approx((0.5 + 0.8 + 0.0) / 3)
    assert m.balanced_accuracy(y, pred, 3) == pytest.approx(0.5)


def test_macro_f1_ignores_classes_absent_from_y_and_perfect_is_one():
    y = np.array([0, 1, 0, 1])
    assert m.macro_f1(y, y, 5) == 1.0


def test_ece_zero_when_confidence_equals_accuracy_and_positive_when_overconfident():
    y = np.array([0, 1])
    perfect = np.array([[1.0, 0.0], [0.0, 1.0]])
    assert m.ece(y, perfect) == pytest.approx(0.0)
    over = np.array([[0.99, 0.01], [0.99, 0.01]])  # one right, one wrong, 0.99 confident
    assert m.ece(y, over) == pytest.approx(0.49)


def test_input_validation():
    with pytest.raises(ValueError):
        m.ece(np.array([0]), np.array([0.5, 0.5]))
    with pytest.raises(ValueError):
        m.ece(np.array([3]), np.array([[0.5, 0.5]]))
    with pytest.raises(ValueError):
        m.softmax(np.zeros((1, 2)), 0)
    with pytest.raises(ValueError):
        m.threshold_for(np.array([0]), np.array([[1.0, 0.0]]), 0)
    with pytest.raises(ValueError):
        m.bootstrap_ci(np.array([]), np.array([]), lambda a, b: 0.0)


def test_temperature_recovers_an_overconfident_scale():
    rng = np.random.default_rng(0)
    n, k = 3000, 4
    true_logits = rng.normal(size=(n, k)) * 1.5
    y = np.array([rng.choice(k, p=row) for row in m.softmax(true_logits)])
    t = m.fit_temperature(y, true_logits * 3.0)  # model is 3x overconfident
    assert 2.4 < t < 3.6
    assert m.nll(y, m.softmax(true_logits * 3, t)) < m.nll(y, m.softmax(true_logits * 3))


def test_risk_coverage_and_threshold():
    y = np.array([0, 0, 0, 0])
    # third is wrong at confidence 0.7, so only the 0.9 and 0.8 answers are all correct
    p = np.array([[0.9, 0.1], [0.8, 0.2], [0.3, 0.7], [0.6, 0.4]])
    tau = m.threshold_for(y, p, 1.0)
    assert tau == pytest.approx(0.8)
    at = m.at_threshold(y, p, tau)
    assert at["coverage"] == 0.5 and at["selective_accuracy"] == 1.0
    assert m.threshold_for(y, p, 0.75) == pytest.approx(0.6)  # 3 of 4 right at full coverage
    assert m.threshold_for(np.array([1]), np.array([[0.9, 0.1]]), 1.0) == 1.0
    assert np.isnan(m.at_threshold(y, p, 1.1)["selective_accuracy"])


def test_bootstrap_ci_brackets_point_and_mcnemar():
    rng = np.random.default_rng(1)
    y = rng.integers(0, 3, 300)
    pred = np.where(rng.random(300) < 0.8, y, (y + 1) % 3)
    point, lo, hi = m.bootstrap_ci(y, pred, lambda a, b: m.macro_f1(a, b, 3), n=200)
    assert lo <= point <= hi and hi - lo < 0.2
    assert m.mcnemar(y, y, y)["p_value"] == 1.0
    worse = np.where(np.arange(300) < 60, (y + 1) % 3, y)
    assert m.mcnemar(y, y, worse)["p_value"] < 1e-6


def test_eval_view_shape_normalisation_and_any_input_size():
    for size in ((300, 300), (2000, 1500), (167, 245)):
        arr = eval_view(Image.new("RGB", size, (124, 116, 104)))  # ~ImageNet mean colour
        assert arr.shape == (3, SIZE, SIZE) and arr.dtype == np.float32
        assert np.abs(arr).max() < 0.05
    with pytest.raises(ValueError):
        to_array(Image.new("RGB", (10, 10)))


def test_train_view_is_seeded_and_varies():
    img = Image.fromarray(np.random.default_rng(0).integers(0, 255, (300, 400, 3), dtype=np.uint8))
    a = train_view(img, np.random.default_rng(5))
    b = train_view(img, np.random.default_rng(5))
    c = train_view(img, np.random.default_rng(6))
    assert a.shape == (3, SIZE, SIZE)
    assert np.array_equal(a, b) and not np.array_equal(a, c)
