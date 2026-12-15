# Model card — Crop disease classifier (rice), v0

**Status:** Trained 15 Dec 2026 (v0.1.0). Served **only in shadow mode, off by default**
(`LEAF_CLASSIFIER_MODE`, DECISIONS D-066) · **Risk tier:** High · **Code:** `ml/cg_ml/train/`,
`ml/cg_ml/export/classifier.py`, served by `backend/app/ml/leaf_classifier.py` · **Report:**
`ml/reports/eval/classifier-v0.json` · **Registry:** `ml/registry/classifier-v0.json`

## Intended use
Classify a phone photo of a single rice leaf into one of 7 classes (healthy, bacterial leaf
blight, brown spot, narrow brown spot, blast, sheath blight, tungro) **as decision support**,
abstaining when uncertain. In v0 its answer is stored next to the vision model's in the
**staff-only** triage record and is never shown to a farmer.

## Out of scope
Other crops; whole-field or drone images; insect pests; severity estimation; nutrient deficiency;
any use as the sole basis for chemical application without reading the cited advice.
**Non-rice and non-leaf photos are not rejected by this model** (no OOD detector yet).

## Training data
D1 RiceLeafBD + D2 RiceLeafDisease-BD5 (CC BY 4.0, field images from Sylhet, Dhaka and Savar),
SHA-256 verified against the published hashes. After integrity checks: 4,710 images.
pHash near-duplicate groups (Hamming <= 6): 3,724 groups, 749 with more than one image;
68 images in mixed-label groups were excluded. Split `ml/configs/split_v1.csv`: 70/15/15 by
group, stratified by (label, source), seed 20261016 (train 3,248 · val 695 · test 699).
No synthetic data.

## Method
Frozen ImageNet backbones (torchvision `mobilenet_v3_large` IMAGENET1K_V2 and `efficientnet_b0`
IMAGENET1K_V1); features from the evaluation view plus 2 augmented views per training image;
class-weighted multinomial logistic regression (StandardScaler, regularisation grid on val).
Temperature scaling on val (T = 1.18). Threshold tau = lowest confidence with val selective
accuracy >= 0.95 (tau = 0.686). The selection rule was written before the test split was read; <!-- honesty-ok: measured by `make ml-train`, ml/reports/eval/classifier-v0.json -->
test was read once, for the chosen model only. Fine-tuning and the larger candidates in
`vision-model.md` were not tried (CPU only; D-066). Reproduce: `make ml-train`.

Validation macro-F1 (95 % bootstrap CI): MobileNetV3-L 0.918 [0.893, 0.939] (chosen), <!-- honesty-ok: measured by `make ml-train`, ml/reports/eval/classifier-v0.json -->
EfficientNet-B0 0.907 [0.884, 0.928].

## Evaluation (test split, n = 699, read once)
| Metric | Target | Measured |
|---|---|---|
| Macro-F1 (95 % CI) | >= 0.85 | **0.911 [0.888, 0.932]** |
| Accuracy (95 % CI) | report | 0.921 [0.900, 0.940] |
| Balanced accuracy | report | 0.906 | <!-- honesty-ok: measured by `make ml-train`, ml/reports/eval/classifier-v0.json -->
| Lowest per-class recall | >= 0.85 each | **0.743 narrow brown spot — below target**; brown spot 0.868 |
| ECE (15 bins, after T) | <= 0.05 | 0.018 |
| Selective accuracy / coverage @ tau | >= 0.95 / report | 0.964 / 0.903 | <!-- honesty-ok: measured by `make ml-train`, ml/reports/eval/classifier-v0.json -->
| AURC | report | 0.014 |
| OOD AUROC | >= 0.90 | **not measured** (no OOD set) | <!-- honesty-ok: measured by `make ml-train`, ml/reports/eval/classifier-v0.json -->

Per class (recall with 95 % CI · precision · F1):

| Class | n | Recall | Precision | F1 |
|---|---|---|---|---|
| healthy | 162 | 0.944 [0.907, 0.976] | 0.916 | 0.930 |
| bacterial leaf blight | 61 | 0.918 [0.845, 0.983] | 0.903 | 0.911 |
| brown spot | 53 | 0.868 [0.769, 0.954] | 0.958 | 0.911 |
| narrow brown spot | 70 | 0.743 [0.644, 0.846] | 0.813 | 0.776 |
| blast | 108 | 0.954 [0.911, 0.990] | 0.945 | 0.949 |
| sheath blight | 94 | 0.968 [0.931, 1.000] | 0.948 | 0.958 |
| tungro | 151 | 0.947 [0.905, 0.980] | 0.935 | 0.941 |

Main confusions: narrow brown spot <-> healthy (9 each way), narrow brown spot -> blast (5),
bacterial leaf blight <-> tungro (4-5 each way), brown spot -> tungro (5).

Export: ONNX fp32 matches PyTorch on all test images (max logit difference 6e-5). The int8
dynamic-quantised model **failed** the parity gate (65 % top-1 agreement, 33-point macro-F1 drop),
so fp32 (11.9 MB) is shipped, as the rule requires.

Reference (not ours): the D1 authors report 91.5 % accuracy with EfficientNet-V2 on their own
split [P1]; different split, classes and metric, so not comparable to our numbers.

## Per-group results
Per source, on the two classes both datasets contain: healthy D1 1.000 (n 38), D2 0.927 (n 124);
tungro D1 0.922 (n 77), D2 0.973 (n 74). **Source probe:** a linear probe on the same features
tells D1 from D2 with 100 % val accuracy on these shared classes (chance 63 %), so the features
carry the photo source very strongly. Not yet measured: region, brightness, blur, phone model.

## Known limitations
- 5 of 7 classes come from one source only, so disease and photo source are entangled; part of
  the measured accuracy may be source recognition (see the source probe above).
- Test images come from the same two public datasets; **no farmer photos**. Expect lower accuracy
  in the field. No claim of field loss reduction.
- No OOD rejection; multiple simultaneous diseases -> single label only.
- Narrow brown spot recall (0.74) is below the 0.85 target; it is not in the knowledge base
  (`kb_code` null) and is mostly confused with healthy.
- Covers 6 of the app's 9 knowledge-base diseases.
- int8 export failed parity; only fp32 is usable.

## Ethical considerations
Wrong output can cause economic loss or pesticide misuse. That is why v0 is shadow-only and staff
see it only as a second opinion. Before any farmer-facing use: farmer-photo test set, OOD set,
agronomist review, and a fresh model card.

## Versioning
`ml/registry/classifier-v0.json` holds file name, bytes, SHA-256, backbone, tau and classes; the
backend pins the same SHA-256 and file name (`tests/unit/test_leaf_classifier.py` keeps them in
sync). The weights are gitignored: produce them with `make ml-train` (a re-run on other hardware may give a
different SHA-256; then re-pin both places) or get the file from the ML owner.
