"""e5-small embedder (spec 10.3; DECISIONS D-059). 19 Oct exit check: embedder parity test.

The model files are gitignored (`ml/artifacts/embedder/`, made by `python -m cg_ml.export.embedder`).
Tests that need them are skipped with the reason when absent; everything else runs everywhere.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# numpy/onnxruntime/tokenizers live in requirements-embed.txt (not CI's dev set): skip, don't fail.
np = pytest.importorskip("numpy", reason="pip install --no-deps -r requirements-embed.txt")

from app.rag import embedder as emb  # noqa: E402 - after the importorskip on purpose

ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / "ml" / "artifacts" / "embedder"
MANIFEST = ROOT / "ml" / "registry" / "embedder-e5-small.json"
HAVE_MODEL = (MODEL_DIR / emb.MODEL_FILE).is_file() and (MODEL_DIR / emb.TOKENIZER_FILE).is_file()
needs_model = pytest.mark.skipif(not HAVE_MODEL, reason="run `python -m cg_ml.export.embedder`")


# -- pure parts -------------------------------------------------------------------------------------
def test_mean_pool_ignores_padding_and_normalises():
    hidden = np.array([[[3.0, 4.0], [100.0, 100.0]]], dtype=np.float32)
    mask = np.array([[1, 0]])
    out = emb.mean_pool(hidden, mask)
    assert np.allclose(out, [[0.6, 0.8]])
    assert out.dtype == np.float32


def test_mean_pool_zero_vector_and_empty_mask_stay_finite():
    out = emb.mean_pool(np.zeros((1, 2, 3), dtype=np.float32), np.array([[0, 0]]))
    assert np.all(np.isfinite(out)) and np.allclose(out, 0)


def test_pinned_hashes_match_the_committed_manifest():
    files = json.loads(MANIFEST.read_text(encoding="utf-8"))["files"]
    assert files["model.int8.onnx"]["sha256"] == emb.MODEL_SHA256
    assert files["tokenizer.json"]["sha256"] == emb.TOKENIZER_SHA256
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["dimensions"] == emb.DIMENSIONS and manifest["licence"].startswith("MIT")


# -- refusals (fail closed for the model, open for availability) ------------------------------------
def test_missing_files_refused(tmp_path):
    with pytest.raises(emb.EmbedderUnavailableError) as exc:
        emb.Embedder(tmp_path / "m.onnx", tmp_path / "t.json")
    assert exc.value.reason == "files_missing"


def test_swapped_model_refused(tmp_path):
    (tmp_path / "m.onnx").write_bytes(b"not the pinned model")
    (tmp_path / "t.json").write_text("{}")
    with pytest.raises(emb.EmbedderUnavailableError) as exc:
        emb.Embedder(tmp_path / "m.onnx", tmp_path / "t.json")
    assert exc.value.reason == "sha256_mismatch"


def test_unloadable_model_refused(tmp_path):
    (tmp_path / "m.onnx").write_bytes(b"garbage onnx")
    (tmp_path / "t.json").write_text("{}")
    with pytest.raises(emb.EmbedderUnavailableError) as exc:
        emb.Embedder(tmp_path / "m.onnx", tmp_path / "t.json", model_sha256=None,
                     tokenizer_sha256=None)  # fmt: skip
    assert exc.value.reason == "load_failed"


def test_runtime_missing_refused(tmp_path, monkeypatch):
    (tmp_path / "m.onnx").write_bytes(b"x")
    (tmp_path / "t.json").write_text("{}")
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(emb.EmbedderUnavailableError) as exc:
        emb.Embedder(tmp_path / "m.onnx", tmp_path / "t.json", model_sha256=None,
                     tokenizer_sha256=None)  # fmt: skip
    assert exc.value.reason == "runtime_missing"


@pytest.fixture(autouse=True)
def _fresh_state():
    emb.reset_for_tests()
    yield
    emb.reset_for_tests()


def _settings(mode, directory):
    return SimpleNamespace(embeddings_mode=mode, embedder_dir=str(directory), embedder_threads=1)


def test_keyword_only_mode_never_loads(tmp_path):
    assert emb.embedder_status("keyword_only") == "keyword_only"  # before any request
    assert emb.get_embedder(_settings("keyword_only", tmp_path)) is None
    assert emb.embedder_status() == "keyword_only"


def test_failed_load_degrades_to_keyword_only_once(tmp_path, monkeypatch):
    calls = []
    real = emb.Embedder

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(emb, "Embedder", counting)
    settings = _settings("hybrid", tmp_path)
    assert emb.get_embedder(settings) is None
    assert emb.get_embedder(settings) is None
    assert emb.embedder_status() == "keyword_only:files_missing"
    assert len(calls) == 1  # no reload storm on every request


# -- with the real model ------------------------------------------------------------------------
@pytest.fixture(scope="module")
def model():
    return emb.Embedder(MODEL_DIR / emb.MODEL_FILE, MODEL_DIR / emb.TOKENIZER_FILE)


@needs_model
def test_shapes_norms_and_prefixes(model):
    q = model.embed_queries(["ব্লাস্ট রোগ হলে কী করব?", "brown spot"])
    p = model.embed_passages(["পটাশ সার দিন।"])
    assert q.shape == (2, 384) and p.shape == (1, 384)
    assert np.allclose(np.linalg.norm(q, axis=1), 1.0, atol=1e-4)
    assert model.embed_queries([]).shape == (0, 384)
    assert not np.allclose(model.embed_queries(["x"]), model.embed_passages(["x"]))


@needs_model
def test_batches_match_single_calls(model):
    texts = [f"ধানের পাতায় দাগ {i}" for i in range(20)]
    together = model.embed_passages(texts)
    alone = np.vstack([model.embed_passages([t]) for t in texts])
    assert np.allclose(together, alone, atol=1e-4)


@needs_model
def test_long_text_is_truncated_not_failed(model):
    assert model.embed_passages(["ধান " * 3000]).shape == (1, 384)
    assert model.count_tokens("ধান " * 3000) == emb.MAX_TOKENS


@needs_model
@pytest.mark.parametrize("disease", ["tungro", "rice_blast", "brown_spot", "ufra"])
def test_chunks_are_searchable_by_disease_name(model, disease):
    """Smoke check only (19 Oct exit: "chunks searchable"); Recall@8 is measured on 20 Oct."""
    kb = json.loads((ROOT / "backend" / "app" / "data" / "kb_brri_rice.json").read_text("utf-8"))
    passages = model.embed_passages([c["text"] for c in kb["chunks"]])
    query = model.embed_queries([kb["diseases"][disease]["bn"] + " এর লক্ষণ"])[0]
    top3 = [kb["chunks"][i]["disease"] for i in np.argsort(-(passages @ query))[:3]]
    assert disease in top3


@needs_model
def test_parity_int8_vs_fp32_on_50_sentences():
    sys.path.insert(0, str(ROOT / "backend" / "scripts"))
    if not (MODEL_DIR / "model.fp32.onnx").is_file():
        pytest.skip("fp32 reference not downloaded")
    import embedder_parity

    result = embedder_parity.run(MODEL_DIR)
    assert result["sentences"] == 50
    assert result["min_cosine"] >= 0.99, result


@needs_model
def test_status_after_successful_load():
    settings = _settings("hybrid", MODEL_DIR)
    assert emb.get_embedder(settings) is emb.get_embedder(settings)  # one shared instance
    assert emb.embedder_status() == "hybrid"
