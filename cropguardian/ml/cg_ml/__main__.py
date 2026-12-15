"""CLI: `python -m cg_ml data download|verify|prepare|eda [--dataset D1] [--limit N]`.

Paths default to the repo layout (run from anywhere); heavy data lives in gitignored ml/data/
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from cg_ml.data import download as dl
from cg_ml.data import eda, extract, manifest, prepare
from cg_ml.data.taxonomy import Taxonomy, load_labels

ML = Path(__file__).resolve().parents[1]
CONFIGS = ML / "configs"
RAW = ML / "data" / "raw"
EXTRACTED = ML / "data" / "extracted"
PROCESSED = ML / "data" / "processed"
EDA_DIR = ML / "reports" / "eda"
LOCK = CONFIGS / "data_lock.json"


def _selected(m: dict[str, Any], dataset: str | None) -> list[manifest.Archive]:
    items = manifest.archives(m, dataset)
    if not items:
        raise SystemExit(f"no archives for dataset {dataset!r}")
    return items


def cmd_download(args: argparse.Namespace) -> int:
    m = manifest.load_manifest(CONFIGS / "data_manifest.yaml")
    for a in _selected(m, args.dataset):
        if not a.url:
            sys.stdout.write(f"skip {a.dataset}/{a.filename}: no URL (pending)\n")
            continue
        path = dl.download(a, RAW)
        sys.stdout.write(f"downloaded {path.name} ({path.stat().st_size} bytes)\n")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    m = manifest.load_manifest(CONFIGS / "data_manifest.yaml")
    report: dict[str, Any] = {}
    status = 0
    for a in _selected(m, args.dataset):
        path = RAW / a.filename
        pending = m["datasets"][a.dataset].get("status") == "pending_download"
        if pending and args.dataset is None and not path.exists():
            # not needed yet (e.g. D3 for the leaf gate): name it explicitly to check it
            sys.stdout.write(f"skip {a.dataset}/{a.filename}: pending_download\n")
            continue
        if not path.exists():
            sys.stdout.write(f"MISSING {a.dataset}/{a.filename}\n")
            status = 1
            continue
        try:
            digest = manifest.verify_archive(path, a, LOCK)
        except manifest.ChecksumMismatchError as exc:
            sys.stdout.write(f"MISMATCH {exc}\n")
            status = 2
            continue
        report[f"{a.dataset}/{a.filename}"] = {
            "sha256": digest, "size_bytes": path.stat().st_size,
            "matches_published": a.sha256_published == digest,
        }  # fmt: skip
        sys.stdout.write(f"OK {a.dataset}/{a.filename} {digest[:16]}...\n")
    out = ML / "reports" / "data_verify.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


def cmd_prepare(args: argparse.Namespace) -> int:
    m = manifest.load_manifest(CONFIGS / "data_manifest.yaml")
    taxonomy = Taxonomy(load_labels(CONFIGS / "labels.yaml"))
    datasets = [args.dataset] if args.dataset else [
        k for k, v in m["datasets"].items() if v["status"] == "training_source"
    ]  # fmt: skip
    all_records: list[prepare.FileRecord] = []
    for ds in datasets:
        for a in manifest.archives(m, ds):
            path = RAW / a.filename
            if not path.exists():
                raise SystemExit(f"{path} missing: run `data download` first")
            manifest.verify_archive(path, a, LOCK)  # abort on mismatch (spec 9.4 step 1)
            dest = EXTRACTED / ds
            if not dest.exists() or not any(dest.rglob("*")):
                n = extract.extract(path, dest)
                sys.stdout.write(f"extracted {n} files to {dest}\n")
        records = prepare.prepare_dataset(
            ds, EXTRACTED / ds, PROCESSED / ds, taxonomy, limit=args.limit
        )
        prepare.write_records(records, EDA_DIR / f"files_{ds}.csv")
        claimed = m["datasets"][ds].get("classes_claimed_by_page")
        summary = prepare.summarise(records, claimed, taxonomy, ds)
        prepare.write_summary(summary, EDA_DIR / f"summary_{ds}.json")
        sys.stdout.write(f"{ds}: {json.dumps(summary['by_status'])}\n")
        all_records.extend(records)
    return 0


def cmd_eda(_args: argparse.Namespace) -> int:
    files = sorted(EDA_DIR.glob("files_*.csv"))
    if not files:
        raise SystemExit("no files_*.csv: run `data prepare` first")
    written = eda.make_figures(eda.read_records(files), EDA_DIR)
    for p in written:
        sys.stdout.write(f"wrote {p.relative_to(ML.parent)}\n")
    return 0


SPLIT_CSV = CONFIGS / "split_v1.csv"
FEATURES = ML / "data" / "features"
ARTIFACTS = ML / "data" / "artifacts"
EVAL_DIR = ML / "reports" / "eval"
REGISTRY = ML / "registry" / "classifier-v0.json"


def cmd_split(_args: argparse.Namespace) -> int:
    from collections import Counter

    from PIL import Image

    from cg_ml import SEED
    from cg_ml.data import split

    items: list[split.Item] = []
    for csv_path in sorted(EDA_DIR.glob("files_*.csv")):
        for r in eda.read_records([csv_path]):
            if r["status"] == "ok":
                items.append(split.Item(r["processed_rel_path"], r["dataset"], r["class_code"]))
    if not items:
        raise SystemExit("no usable images: run `data prepare` first")
    hashes = []
    for it in items:
        with Image.open(PROCESSED / it.dataset / it.path) as im:
            hashes.append(split.phash(im))
    rows = split.assign(items, split.groups(hashes), SEED)
    split.write_split(rows, SPLIT_CSV)
    counts = Counter((r.split, r.item.label) for r in rows)
    summary = {
        "images": len(rows),
        "groups": len({r.group for r in rows}),
        "multi_image_groups": sum(1 for g, n in Counter(r.group for r in rows).items() if n > 1),
        "excluded_mixed_label_images": sum(r.split == "excluded" for r in rows),
        "by_split": {s: sum(r.split == s for r in rows) for s in (*split.SPLITS, "excluded")},
        "by_split_and_class": {f"{s}/{c}": n for (s, c), n in sorted(counts.items())},
        "max_hamming": split.MAX_DISTANCE,
        "seed": SEED,
    }
    out = EDA_DIR / "split_v1_summary.json"
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sys.stdout.write(json.dumps(summary["by_split"]) + "\n")
    return 0


def cmd_train(_args: argparse.Namespace) -> int:
    import time

    from cg_ml.data import split
    from cg_ml.export import classifier as ex
    from cg_ml.train import pipeline

    rows = split.read_split(SPLIT_CSV)
    classes = [c["code"] for c in load_labels(CONFIGS / "labels.yaml")["classes"]]
    results, feats_by = [], {}
    for b in pipeline.BACKBONES:
        started = time.monotonic()
        feats_by[b.name] = pipeline.extract(b, rows, PROCESSED, FEATURES)
        res = pipeline.train_backbone(b, feats_by[b.name], classes)
        res["seconds"] = round(time.monotonic() - started, 1)
        results.append(res)
        sys.stdout.write(f"{b.name}: val macro-F1 {res['val']['macro_f1']}\n")
    chosen = pipeline.select(results)
    feats = feats_by[chosen["backbone"]]
    test = pipeline.evaluate_test(chosen, feats, classes)  # the ONE look at test
    probe = pipeline.source_probe(feats)

    module = ex.build_module(chosen["backbone"], chosen["head"], chosen["temperature"])
    fp32, int8 = ARTIFACTS / "classifier.fp32.onnx", ARTIFACTS / "classifier.int8.onnx"
    ex.export(module, fp32)
    ex.quantise(fp32, int8)
    yva = pipeline._encode(feats["val_label"], classes)
    xva = np.stack(_val_arrays(rows))
    ref = ex.run(fp32, xva)
    ref_parity = ex.parity(
        yva,
        pipeline.logits_of(chosen["head"], feats["val_x"]) / chosen["temperature"],
        ref,
        len(classes),
    )
    q_parity = ex.parity(yva, ref, ex.run(int8, xva), len(classes))
    shipped = int8 if q_parity["passes"] else fp32

    report = {
        "model": "kaktarua-leaf-classifier",
        "version": "0.1.0",
        "split": "ml/configs/split_v1.csv",
        "classes": classes,
        "selection_rule": pipeline.__doc__,
        "candidates_val": [{k: v for k, v in r.items() if k != "head"} for r in results],
        "chosen": chosen["backbone"],
        "temperature": round(chosen["temperature"], 4),
        "tau": round(chosen["tau"], 4),
        "tau_rule": f"lowest confidence with val selective accuracy >= {pipeline.TARGET_ACC}",
        "test": test,
        "source_probe_shared_classes": probe,
        "export": {
            "torch_vs_onnx_fp32": ref_parity,
            "int8_vs_fp32": q_parity,
            "shipped": shipped.name,
        },
        "environment": pipeline.environment(),
        "synthetic": False,
        "limitations": [
            "Test images come from the same two public datasets (Sylhet, Dhaka, Savar);"
            " no farmer photos.",
            "5 of 7 classes come from one source only, so disease and source are entangled.",
            "No out-of-distribution set: non-rice photos are NOT rejected by this model.",
            "Covers 6 of the app's 9 knowledge-base diseases (+ narrow brown spot, not in the KB).",
        ],
    }
    pipeline.save_json(report, EVAL_DIR / "classifier-v0.json")
    pipeline.save_json(
        {
            "name": "kaktarua-leaf-classifier",
            "version": "0.1.0",
            "file": shipped.name,
            "bytes": shipped.stat().st_size,
            "sha256": pipeline.sha256(shipped),
            "backbone": chosen["backbone"],
            "backbone_weights": f"torchvision {chosen['weights']} (ImageNet)",
            "input": "float32 [N,3,224,224]; shorter side 256, centre crop 224, ImageNet mean/std",
            "output": "temperature-calibrated logits; softmax gives probabilities",
            "classes": classes,
            "tau": round(chosen["tau"], 4),
            "report": "ml/reports/eval/classifier-v0.json",
            "licence": "weights: BSD-3-Clause (torchvision); data: CC BY 4.0 (D1, D2)",
        },
        REGISTRY,
    )
    sys.stdout.write(
        f"chosen {chosen['backbone']}; test macro-F1 {test['macro_f1']}; shipped {shipped.name}\n"
    )
    return 0


def _val_arrays(rows: list[Any]) -> list[Any]:
    from PIL import Image

    from cg_ml.train.preprocess import eval_view

    out = []
    for r in rows:
        if r.split == "val":
            with Image.open(PROCESSED / r.item.dataset / r.item.path) as im:
                out.append(eval_view(im))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cg_ml")
    sub = parser.add_subparsers(dest="group", required=True)
    data = sub.add_parser("data").add_subparsers(dest="cmd", required=True)
    commands = {
        "download": cmd_download,
        "verify": cmd_verify,
        "prepare": cmd_prepare,
        "eda": cmd_eda,
        "split": cmd_split,
    }
    for name, fn in commands.items():
        p = data.add_parser(name)
        p.add_argument("--dataset", default=None)
        p.add_argument("--limit", type=int, default=None)
        p.set_defaults(fn=fn)
    model = sub.add_parser("model").add_subparsers(dest="cmd", required=True)
    model.add_parser("train").set_defaults(fn=cmd_train)
    args = parser.parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
