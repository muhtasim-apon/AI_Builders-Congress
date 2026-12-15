"""Train, select, calibrate and evaluate the leaf classifier (vision-model.md, adapted to CPU).

Why frozen backbones + a linear head (DECISIONS D-066): no GPU on the team laptop and about 4.7k
images. ImageNet features from two small CNNs are extracted once (train images also get augmented
views), then a class-weighted multinomial logistic regression is fitted per backbone.

Selection rule, fixed before the test split is read (vision-model.md sec 3, shortened):
  1. rank backbones by validation macro-F1;
  2. if the runner-up's val macro-F1 is inside the leader's 95 % bootstrap CI, prefer lower val ECE
     (after temperature scaling), then the smaller model;
  3. evaluate ONLY the chosen model on test, once. Losers are reported on val only.
Abstention threshold tau: lowest confidence with selective accuracy >= TARGET_ACC on val.
"""

from __future__ import annotations

import hashlib
import json
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from PIL import Image

from cg_ml import SEED
from cg_ml.data.split import Assigned
from cg_ml.train import metrics
from cg_ml.train.preprocess import eval_view, train_view

TARGET_ACC = 0.95
AUG_VIEWS = 2
BATCH = 32
C_GRID = (0.01, 0.03, 0.1, 0.3, 1.0, 3.0)


@dataclass(frozen=True)
class Backbone:
    name: str
    weights: str
    dim: int
    params_m: float


BACKBONES = (
    Backbone("mobilenet_v3_large", "IMAGENET1K_V2", 960, 3.0),  # params of features only (approx)
    Backbone("efficientnet_b0", "IMAGENET1K_V1", 1280, 4.0),
)


def load_backbone(b: Backbone) -> Any:
    import torch
    import torchvision.models as tm

    model = getattr(tm, b.name)(weights=b.weights).eval()

    class Features(torch.nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.features, self.pool = model.features, model.avgpool

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return torch.flatten(self.pool(self.features(x)), 1)

    return Features().eval()


def _batched(net: Any, arrays: list[npt.NDArray[np.float32]]) -> npt.NDArray[np.float32]:
    import torch

    out = []
    with torch.inference_mode():
        for i in range(0, len(arrays), BATCH):
            out.append(net(torch.from_numpy(np.stack(arrays[i : i + BATCH]))).numpy())
    return np.concatenate(out).astype(np.float32)


def extract(b: Backbone, rows: list[Assigned], image_root: Path, cache: Path) -> dict[str, Any]:
    """Features per split (train also gets AUG_VIEWS augmented copies). Cached as .npz."""
    target = cache / f"{b.name}.npz"
    if target.exists():
        data = np.load(target, allow_pickle=False)
        return {k: data[k] for k in data.files}
    net = load_backbone(b)
    rng = np.random.default_rng(SEED)
    out: dict[str, Any] = {}
    for split in ("train", "val", "test"):
        part = [r for r in rows if r.split == split]
        feats, labels, sources, views = [], [], [], []
        for start in range(0, len(part), 256):  # bound memory: 256 images at a time
            chunk = part[start : start + 256]
            arrays, meta = [], []
            for r in chunk:
                with Image.open(image_root / r.item.dataset / r.item.path) as im:
                    im.load()
                    arrays.append(eval_view(im))
                    meta.append((r.item.label, r.item.dataset, 0))
                    if split == "train":
                        for v in range(AUG_VIEWS):
                            arrays.append(train_view(im, rng))
                            meta.append((r.item.label, r.item.dataset, v + 1))
            feats.append(_batched(net, arrays))
            for lab, ds, v in meta:
                labels.append(lab)
                sources.append(ds)
                views.append(v)
        out[f"{split}_x"] = np.concatenate(feats)
        out[f"{split}_label"] = np.array(labels)
        out[f"{split}_source"] = np.array(sources)
        out[f"{split}_view"] = np.array(views)
    cache.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(target, **out)
    return out


def fit_head(x: npt.NDArray[np.float32], y: npt.NDArray[np.int64], c: float) -> Any:
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    head = make_pipeline(
        StandardScaler(),
        LogisticRegression(
            alpha=1.0 / c, max_iter=3000, class_weight="balanced", random_state=SEED
        ),
    )
    return head.fit(x, y)


def logits_of(head: Any, x: npt.NDArray[np.float32]) -> npt.NDArray[np.float64]:
    return np.asarray(head.decision_function(x), dtype=np.float64)


def _encode(labels: npt.NDArray[Any], classes: list[str]) -> npt.NDArray[np.int64]:
    index = {c: i for i, c in enumerate(classes)}
    return np.array([index[str(lab)] for lab in labels], dtype=np.int64)


def train_backbone(b: Backbone, feats: dict[str, Any], classes: list[str]) -> dict[str, Any]:
    k = len(classes)
    ytr, yva = _encode(feats["train_label"], classes), _encode(feats["val_label"], classes)
    best: dict[str, Any] | None = None
    grid = []
    for c in C_GRID:
        head = fit_head(feats["train_x"], ytr, c)
        f1 = metrics.macro_f1(yva, logits_of(head, feats["val_x"]).argmax(1), k)
        grid.append({"C": c, "val_macro_f1": round(f1, 4)})
        if best is None or f1 > best["f1"]:
            best = {"C": c, "f1": f1, "head": head}
    assert best is not None
    head = best["head"]
    lv = logits_of(head, feats["val_x"])
    temperature = metrics.fit_temperature(yva, lv)
    pv = metrics.softmax(lv, temperature)
    pred = pv.argmax(1)
    f1, lo, hi = metrics.bootstrap_ci(yva, pred, lambda a, p: metrics.macro_f1(a, p, k), seed=SEED)
    tau = metrics.threshold_for(yva, pv, TARGET_ACC)
    return {
        "backbone": b.name,
        "weights": b.weights,
        "C_grid": grid,
        "C": best["C"],
        "head": head,
        "temperature": temperature,
        "tau": tau,
        "val": {
            "macro_f1": [round(f1, 4), round(lo, 4), round(hi, 4)],
            "ece_before_T": round(metrics.ece(yva, metrics.softmax(lv)), 4),
            "ece_after_T": round(metrics.ece(yva, pv), 4),
            "nll_after_T": round(metrics.nll(yva, pv), 4),
            "at_tau": metrics.at_threshold(yva, pv, tau),
            "n": len(yva),
        },
    }


def select(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The fixed rule from the module docstring. Pure; unit-tested."""
    ranked = sorted(results, key=lambda r: -r["val"]["macro_f1"][0])
    leader, others = ranked[0], ranked[1:]
    close = [r for r in others if r["val"]["macro_f1"][0] >= leader["val"]["macro_f1"][1]]
    if not close:
        return leader
    pool = [leader, *close]
    size = {b.name: b.params_m for b in BACKBONES}
    return min(pool, key=lambda r: (r["val"]["ece_after_T"], size.get(r["backbone"], 99)))


def evaluate_test(
    chosen: dict[str, Any], feats: dict[str, Any], classes: list[str]
) -> dict[str, Any]:
    k = len(classes)
    y = _encode(feats["test_label"], classes)
    p = metrics.softmax(logits_of(chosen["head"], feats["test_x"]), chosen["temperature"])
    pred = p.argmax(1)
    pc = metrics.per_class(y, pred, k)
    per_class: dict[str, Any] = {}
    for i, c in enumerate(classes):
        mask = y == i

        def rec(a: npt.NDArray[np.int64], b: npt.NDArray[np.int64], cls: int = i) -> float:
            sel = a == cls
            return float((b[sel] == cls).mean()) if sel.any() else 0.0

        _, rlo, rhi = metrics.bootstrap_ci(y, pred, rec, seed=SEED) if mask.any() else (0, 0, 0)
        per_class[c] = {
            "support": int(pc["support"][i]),
            "precision": round(float(pc["precision"][i]), 4),
            "recall": round(float(pc["recall"][i]), 4),
            "recall_ci95": [round(rlo, 4), round(rhi, 4)],
            "f1": round(float(pc["f1"][i]), 4),
        }
    f1, lo, hi = metrics.bootstrap_ci(y, pred, lambda a, b: metrics.macro_f1(a, b, k), seed=SEED)
    acc, alo, ahi = metrics.bootstrap_ci(y, pred, lambda a, b: float((a == b).mean()), seed=SEED)
    top3 = float(np.mean([y[i] in np.argsort(-p[i])[:3] for i in range(len(y))]))
    # per-source recall on the two classes both datasets share (statistics.md sec 3, check 2)
    sources = feats["test_source"]
    per_source: dict[str, Any] = {}
    for c in ("healthy", "tungro"):
        if c not in classes:
            continue
        ci = classes.index(c)
        per_source[c] = {
            str(s): {
                "n": int(((y == ci) & (sources == s)).sum()),
                "recall": round(float((pred[(y == ci) & (sources == s)] == ci).mean()), 4)
                if ((y == ci) & (sources == s)).any()
                else None,
            }
            for s in sorted(set(sources.tolist()))
        }
    rc = metrics.risk_coverage(y, p)
    return {
        "n": len(y),
        "macro_f1": [round(f1, 4), round(lo, 4), round(hi, 4)],
        "accuracy": [round(acc, 4), round(alo, 4), round(ahi, 4)],
        "balanced_accuracy": round(metrics.balanced_accuracy(y, pred, k), 4),
        "top3_accuracy": round(top3, 4),
        "ece": round(metrics.ece(y, p), 4),
        "aurc": round(rc["aurc"], 4),
        "at_tau": {
            k2: (round(v, 4) if isinstance(v, float) else v)
            for k2, v in metrics.at_threshold(y, p, chosen["tau"]).items()
        },
        "per_class": per_class,
        "confusion": metrics.confusion(y, pred, k).tolist(),
        "per_source_recall": per_source,
    }


def source_probe(feats: dict[str, Any]) -> dict[str, Any]:
    """Can frozen features tell D1 from D2 on the SHARED classes (healthy, tungro)? Trained on
    clean train views, scored on val. Near 1.0 = the source style is easy to recover (confound)."""
    tr = (feats["train_view"] == 0) & np.isin(feats["train_label"], ["healthy", "tungro"])
    va = np.isin(feats["val_label"], ["healthy", "tungro"])
    ys_tr = (feats["train_source"][tr] == "D2").astype(np.int64)
    ys_va = (feats["val_source"][va] == "D2").astype(np.int64)
    if len(set(ys_tr.tolist())) < 2 or len(ys_va) == 0:
        return {"accuracy": None, "note": "needs both sources in train and val"}
    head = fit_head(feats["train_x"][tr], ys_tr, 0.1)
    acc = float((head.predict(feats["val_x"][va]) == ys_va).mean())
    return {
        "accuracy": round(acc, 4),
        "n_val": int(va.sum()),
        "chance": round(max(ys_va.mean(), 1 - ys_va.mean()), 4),
    }


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def environment() -> dict[str, str]:
    import sklearn
    import torch
    import torchvision

    return {
        "python": platform.python_version(),
        "torch": torch.__version__,
        "torchvision": torchvision.__version__,
        "sklearn": sklearn.__version__,
        "numpy": np.__version__,
        "machine": f"{platform.machine()} CPU, no GPU",
    }


def save_json(obj: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, default=_jsonable) + "\n", encoding="utf-8"
    )


def _jsonable(o: Any) -> Any:
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o).__name__)
