"""multilingual-e5-small embedder on onnxruntime (spec 10.3; DECISIONS D-059).

`query: ` / `passage: ` prefixes, mean pooling over the attention mask, L2 normalisation, 384-d.
The int8 file is produced by `ml/cg_ml/export/embedder.py`; its SHA-256 and the tokenizer's are
pinned here and checked before a session is created, so a swapped model is never served.

Fail closed for answers, open for availability: if the files are missing, wrong or cannot load
(e.g. not enough memory on the hosted instance, spec 17.4), `get_embedder()` returns None and the
retriever uses keyword search only. The reason is logged and shown by `embedder_status()`.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

# numpy/onnxruntime are imported only when embedding: the API image does not ship them while
# EMBEDDINGS_MODE=keyword_only, and /health imports this module.
if TYPE_CHECKING:
    import numpy as np

log = structlog.get_logger(__name__)

DIMENSIONS = 384
MAX_TOKENS = 512
# One text per run: int8 dynamic quantisation scales activations over the whole batch, so a
# batched text's vector depends on its batch-mates. Stored vectors must be reproducible.
BATCH = 1
MODEL_FILE = "model.int8.onnx"
TOKENIZER_FILE = "tokenizer.json"
# Same values as ml/registry/embedder-e5-small.json (a test keeps them in sync).
MODEL_SHA256 = "739c8f25bbe6d8a6001cd2f048701da9879140cc67d4e9327716111e869dd717"
TOKENIZER_SHA256 = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"


class EmbedderUnavailableError(RuntimeError):
    """The model cannot be used. `reason` is a short code, safe to log and show."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def mean_pool(hidden: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Mean of token vectors where mask == 1, then L2-normalised (zero rows stay zero)."""
    import numpy as np

    weights = mask[..., None].astype(np.float32)
    summed = (hidden * weights).sum(axis=1)
    counts = np.clip(weights.sum(axis=1), 1e-9, None)
    pooled = summed / counts
    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    return (pooled / np.clip(norms, 1e-12, None)).astype(np.float32)


class Embedder:
    def __init__(
        self,
        model_path: Path,
        tokenizer_path: Path,
        *,
        model_sha256: str | None = MODEL_SHA256,
        tokenizer_sha256: str | None = TOKENIZER_SHA256,
        threads: int = 1,
    ) -> None:
        for path, expected in ((model_path, model_sha256), (tokenizer_path, tokenizer_sha256)):
            if not path.is_file():
                raise EmbedderUnavailableError("files_missing")
            if expected is not None and _sha256(path) != expected:
                raise EmbedderUnavailableError("sha256_mismatch")
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise EmbedderUnavailableError("runtime_missing") from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads  # bounded CPU/memory on a small instance
        options.inter_op_num_threads = 1
        try:
            self._session = ort.InferenceSession(
                str(model_path), options, providers=["CPUExecutionProvider"]
            )
            self._tokenizer = Tokenizer.from_file(str(tokenizer_path))
        except Exception as exc:  # onnxruntime raises its own types (e.g. InvalidProtobuf)
            raise EmbedderUnavailableError("load_failed") from exc
        self._tokenizer.enable_truncation(max_length=MAX_TOKENS)
        self._tokenizer.enable_padding()
        self._inputs = {i.name for i in self._session.get_inputs()}

    def count_tokens(self, text: str) -> int:
        """e5 tokens of a passage as it will be embedded (prefix + specials included)."""
        return len(self._tokenizer.encode("passage: " + text).ids)

    def embed_queries(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([f"query: {t}" for t in texts])

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._embed([f"passage: {t}" for t in texts])

    def _embed(self, texts: list[str]) -> np.ndarray:
        import numpy as np

        if not texts:
            return np.zeros((0, DIMENSIONS), dtype=np.float32)
        out = []
        for start in range(0, len(texts), BATCH):
            encodings = self._tokenizer.encode_batch(texts[start : start + BATCH])
            ids = np.array([e.ids for e in encodings], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
            feed: dict[str, Any] = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            (hidden,) = self._session.run(["last_hidden_state"], feed)
            out.append(mean_pool(hidden, mask))
        return np.vstack(out)


# -- process-wide instance -------------------------------------------------------------------------
_lock = threading.Lock()
_state: dict[str, Any] = {"embedder": None, "status": "not_loaded"}


def get_embedder(settings: Any) -> Embedder | None:
    """The shared embedder, loaded on first use; None means keyword-only retrieval."""
    if settings.embeddings_mode != "hybrid":
        _state["status"] = "keyword_only"
        return None
    with _lock:
        if _state["embedder"] is None and _state["status"] in ("not_loaded", "keyword_only"):
            directory = Path(settings.embedder_dir or ".")
            try:
                _state["embedder"] = Embedder(
                    directory / MODEL_FILE,
                    directory / TOKENIZER_FILE,
                    threads=settings.embedder_threads,
                )
                _state["status"] = "hybrid"
                log.info("embedder_loaded", mode="hybrid")
            except EmbedderUnavailableError as exc:
                _state["status"] = f"keyword_only:{exc.reason}"
                log.warning("embedder_unavailable", reason=exc.reason, mode="keyword_only")
        return _state["embedder"]  # type: ignore[no-any-return]


def embedder_status(mode: str | None = None) -> str:
    """hybrid | keyword_only | keyword_only:<reason> | not_loaded (for /health). With the
    configured `mode`, keyword_only is reported as such even before any request ran."""
    if mode == "keyword_only":
        return "keyword_only"
    return str(_state["status"])


def reset_for_tests() -> None:
    with _lock:
        _state.update(embedder=None, status="not_loaded")
