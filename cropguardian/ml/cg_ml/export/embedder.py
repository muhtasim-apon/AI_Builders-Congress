"""Embedder export (spec 10.3): multilingual-e5-small -> ONNX int8, with pinned inputs.

    python -m cg_ml.export.embedder            # download (if needed), quantise, write manifest

What it does and why:
- Downloads the publisher's own ONNX export (fp32) and tokenizer of `intfloat/multilingual-e5-small`
  at ONE pinned commit, and checks every file's SHA-256 (fixed below once observed). A different
  file at the same path is refused, so the model cannot change under us.
- Quantises the fp32 graph to int8 with onnxruntime dynamic quantisation (QInt8 weights,
  per-channel): portable across CPUs, unlike the publisher's AVX512-VNNI-specific int8 file.
- Writes `ml/registry/embedder-e5-small.json` (committed): revision, file hashes, sizes, licence.
  The parity test (backend/tests/unit/test_embedder_parity.py) compares int8 vs fp32 on 50
  sentences and must reach cosine >= 0.99 (spec 10.3). The spec says "vs the PyTorch model";
  the fp32 ONNX graph is the publisher's export of that model and is used as the reference instead
  of installing torch (disk/space constraint; DECISIONS D-059).
- Model files go to `ml/artifacts/embedder/` (gitignored). Licence: MIT (model card).
"""

from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

REPO = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
LICENCE = "MIT (model card of intfloat/multilingual-e5-small)"
# path in repo -> (local name, sha256). Hashes = the Hugging Face LFS sha256 of these files at
# REVISION (checked against the API on 2026-12-14).
FILES: dict[str, tuple[str, str | None]] = {
    "onnx/model.onnx": (
        "model.fp32.onnx",
        "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
    ),
    "onnx/tokenizer.json": (
        "tokenizer.json",
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    ),
}
MAX_DOWNLOAD = 600 * 1024 * 1024

ML = Path(__file__).resolve().parents[2]
OUT = ML / "artifacts" / "embedder"
MANIFEST = ML / "registry" / "embedder-e5-small.json"
INT8_NAME = "model.int8.onnx"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _ssl_via_os_store() -> None:
    """Use the OS certificate store when `truststore` is installed (TLS-inspecting networks);
    verification is never turned off."""
    try:
        import truststore
    except ImportError:
        return
    truststore.inject_into_ssl()


def download(path_in_repo: str, dest: Path, expected: str | None) -> str:
    if dest.exists():
        digest = sha256_file(dest)
        if expected is None or digest == expected:
            return digest
        dest.unlink()  # wrong bytes on disk: fetch again
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{path_in_repo}"
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as fh:  # noqa: S310 - fixed https host
        total = 0
        for block in iter(lambda: resp.read(1 << 20), b""):
            total += len(block)
            if total > MAX_DOWNLOAD:
                fh.close()
                tmp.unlink()
                raise SystemExit(f"{path_in_repo}: larger than {MAX_DOWNLOAD} bytes, refused")
            fh.write(block)
    digest = sha256_file(tmp)
    if expected is not None and digest != expected:
        tmp.unlink()
        raise SystemExit(f"{path_in_repo}: sha256 {digest} != pinned {expected}")
    tmp.replace(dest)
    return digest


def quantise(fp32: Path, int8: Path) -> None:
    from onnxruntime.quantization import QuantType, quantize_dynamic

    # per-channel: per-tensor int8 failed parity (min cosine 0.978 < 0.99, runs/eval/*-FAIL.json)
    quantize_dynamic(str(fp32), str(int8), weight_type=QuantType.QInt8, per_channel=True)


def export(out: Path = OUT, manifest: Path = MANIFEST) -> dict[str, Any]:
    _ssl_via_os_store()
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, Any] = {}
    for path_in_repo, (name, expected) in FILES.items():
        digest = download(path_in_repo, out / name, expected)
        files[name] = {
            "source": path_in_repo,
            "sha256": digest,
            "bytes": (out / name).stat().st_size,
        }
    int8 = out / INT8_NAME
    if not int8.exists():
        quantise(out / "model.fp32.onnx", int8)
    files[INT8_NAME] = {
        "source": "quantize_dynamic(QInt8, per_channel) of model.fp32.onnx",
        "sha256": sha256_file(int8),
        "bytes": int8.stat().st_size,
    }
    data = {
        "model": REPO,
        "revision": REVISION,
        "licence": LICENCE,
        "dimensions": 384,
        "pooling": "mean over attention mask, then L2 normalise",
        "prefixes": {"query": "query: ", "passage": "passage: "},
        "max_tokens": 512,
        "files": files,
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return data


def main() -> int:
    result = export()
    sys.stdout.write(
        json.dumps({k: v["sha256"] for k, v in result["files"].items()}, indent=1) + "\n"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
