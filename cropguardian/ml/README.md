# ml/ — training, evaluation and knowledge pipelines

Training happens **offline** (free Colab / Kaggle GPUs); only exported ONNX files reach the API.
Datasets and weights are never committed (`.gitignore`; data lives in `ml/data/`).

| Folder | Owner | What |
|---|---|---|
| `cg_ml/` | Taeen | **library** (pure, typed, unit-tested): data pipeline today; training, calibration, evaluation, export to come |
| `configs/` | Taeen | `labels.yaml` (taxonomy), `data_manifest.yaml` (sources, licences, published checksums), `data_lock.json` (our verified hashes) |
| `reports/` | Taeen | generated EDA outputs (`reports/eda/`) and, later, evaluation reports — the only source of displayed numbers |
| `tests/` | Taeen | unit tests for every `cg_ml` module |
| `vision/` | Taeen | classifier training notes, ONNX export notes (design stubs) |
| `outbreak/` | Taeen / Apon | rules v1 parameters, LightGBM v2 plan |
| `rag/` | Salwa | KB ingestion pipeline, golden Q&A set |
| `evaluation/` | Taeen | report template, metrics scripts outline |
| `registry/` | Apon | how model files are versioned, stored and promoted |

Design docs: [`../docs/ai/`](../docs/ai/). Dataset notes: [`../docs/data/datasets.md`](../docs/data/datasets.md).
Measured datasheets and findings: [`../docs/datasheets/`](../docs/datasheets/).

## Quick start (Windows shown; use `bin/` on Linux/macOS)
```
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
python -m cg_ml data download --dataset D1      # resumable; https + host allow-list
python -m cg_ml data verify                     # SHA-256 vs host-published hash and data_lock.json
python -m cg_ml data prepare                    # safe extract, integrity, EXIF, taxonomy, per-image stats
python -m cg_ml data eda                        # figures in ml/reports/eda/
python -m pytest --cov --cov-branch
```

## Status
15 Dec: data pipeline, pHash groups + `configs/split_v1.csv`, and leaf classifier v0 trained and evaluated
(`cg_ml/train/`, `cg_ml/export/`). Test macro-F1 **0.911 [0.888, 0.932]** (n 699, public datasets only),
ECE 0.018, coverage 0.90 at tau 0.686 with selective accuracy 0.96. Full report
`reports/eval/classifier-v0.json`; limits in `../docs/ai/model-cards/disease-classifier.md` (source
confound, no OOD set, narrow brown spot recall 0.74, int8 failed parity so fp32 ships).

## Train (CPU, about 30 min on a laptop)
```
.venv/bin/pip install -r requirements-train.txt --index-url https://download.pytorch.org/whl/cpu \
  --extra-index-url https://pypi.org/simple
make -C .. ml-train      # verify -> prepare -> split -> train both backbones -> select -> test once -> ONNX
```
Weights land in `data/artifacts/` (gitignored). Copy the file named in `registry/classifier-v0.json`
into `LEAF_CLASSIFIER_DIR` and set `LEAF_CLASSIFIER_MODE=shadow` (backend needs onnxruntime). The
backend refuses a file whose SHA-256 differs from the pinned one.

## Measure the hosted vision model (not yet run)
The app's diagnosis comes from a hosted Meta model, not from the local classifier. Its accuracy has
**not been measured yet**. To measure it on the same held-out test photos, through the app's own path
(image re-encode, `vision_v2` prompt, `decision.decide`, daily call cap and budget):
```bash
cd backend   # needs LLAMA_API_KEY, ADVICE_MODE=live and Redis, like the API
python scripts/hosted_vision_eval.py --limit 20                       # at most 20 photos per label
python scripts/hosted_vision_eval.py --limit 20 --ood-dir ../ml/data/ood  # plus drawings, other leaves
```
It writes `ml/reports/eval/hosted-vision-<date>.json` (commit, split SHA-256, per-label recall,
confusion, abstain rate, accuracy when it answered, accuracy per confidence band). Narrow brown spot
is not in the BRRI knowledge base, so "not sure" is the correct app answer for it. Only numbers from
that file may replace "Not yet measured" in the Trust Centre; the thresholds in
`backend/app/domain/decision.py` change only from that data, with a `DECISIONS.md` entry.
