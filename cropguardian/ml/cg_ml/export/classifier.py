"""Export the chosen classifier to ONNX (vision-model.md sec 7) with a parity gate.

The graph = backbone features + global pool + (StandardScaler -> logistic head -> / T) folded into
ONE Linear layer, so the ONNX output is temperature-calibrated logits and the API only applies
softmax. Input: float32 [N, 3, 224, 224], ImageNet-normalised (cg_ml/train/preprocess.py).

int8 dynamic quantisation is tried (per-channel); it ships only if top-1 agreement with fp32 is
>= 99 % on val AND val macro-F1 drops <= 1 point. Otherwise fp32 ships. Both results are recorded.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from cg_ml.train import metrics
from cg_ml.train.pipeline import BACKBONES, load_backbone

PARITY_AGREEMENT = 0.99
PARITY_F1_DROP = 0.01


def folded_linear(
    head: Any, temperature: float
) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]:
    """(W, b) with logits = x @ W.T + b equal to head.decision_function(x) / T."""
    scaler, lr = head.named_steps["standardscaler"], head.named_steps["logisticregression"]
    scale = np.where(scaler.scale_ == 0, 1.0, scaler.scale_)
    w = lr.coef_ / scale
    b = lr.intercept_ - (lr.coef_ * scaler.mean_ / scale).sum(1)
    return (w / temperature).astype(np.float32), (b / temperature).astype(np.float32)


def build_module(backbone_name: str, head: Any, temperature: float) -> Any:
    import torch

    b = next(x for x in BACKBONES if x.name == backbone_name)
    feats = load_backbone(b)
    w, bias = folded_linear(head, temperature)
    linear = torch.nn.Linear(w.shape[1], w.shape[0])
    with torch.no_grad():
        linear.weight.copy_(torch.from_numpy(w))
        linear.bias.copy_(torch.from_numpy(bias))
    return torch.nn.Sequential(feats, linear).eval()


def export(module: Any, path: Path) -> None:
    import torch

    path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        module,
        (torch.zeros(1, 3, 224, 224),),
        str(path),
        input_names=["image"],
        output_names=["logits"],
        dynamic_axes={"image": {0: "n"}, "logits": {0: "n"}},
        opset_version=17,
        dynamo=False,
    )


def run(path: Path, x: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    import onnxruntime as ort

    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    out = [sess.run(["logits"], {"image": x[i : i + 32]})[0] for i in range(0, len(x), 32)]
    return np.concatenate(out)


def quantise(src: Path, dst: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    quantize_dynamic(str(src), str(dst), weight_type=QuantType.QInt8, per_channel=True)


def parity(
    y: npt.NDArray[np.int64], ref: npt.NDArray[np.float32], cand: npt.NDArray[np.float32], k: int
) -> dict[str, Any]:
    agree = float((ref.argmax(1) == cand.argmax(1)).mean())
    drop = metrics.macro_f1(y, ref.argmax(1), k) - metrics.macro_f1(y, cand.argmax(1), k)
    return {
        "top1_agreement": round(agree, 4),
        "macro_f1_drop": round(float(drop), 4),
        "max_abs_logit_diff": round(float(np.abs(ref - cand).max()), 5),
        "passes": agree >= PARITY_AGREEMENT and drop <= PARITY_F1_DROP,
    }
