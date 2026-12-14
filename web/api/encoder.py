"""Sentence encoder for the Vercel deployment.

Mirrors ``sentence-transformers/all-MiniLM-L6-v2``: BERT tokenization with a
256-token cap, mean pooling over the attention mask, then L2 normalisation.

The local app uses PyTorch through ``sentence-transformers``. That stack is
~1.5 GB and cannot fit in a Vercel function, so this port runs the same weights
through ONNX Runtime (quantised int8 build, ~23 MB). Query and corpus vectors
are produced by the *same* encoder here, which keeps the cosine geometry
self-consistent; ``tests/test_web_port.py`` checks it still routes the 35-query
golden set exactly like the Chroma index.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

MAX_TOKENS = 256
VECTOR_DIM = 384


class EncoderError(RuntimeError):
    """Raised when the bundled model cannot be loaded."""


class MiniLMEncoder:
    """Small, synchronous, batch encoder with the MiniLM pooling contract."""

    def __init__(
        self,
        model_path: Path | str,
        tokenizer_path: Path | str,
        *,
        threads: int = 1,
    ) -> None:
        model_path = Path(model_path)
        tokenizer_path = Path(tokenizer_path)
        if not model_path.exists():
            raise EncoderError(f"missing ONNX model at {model_path}")
        if not tokenizer_path.exists():
            raise EncoderError(f"missing tokenizer at {tokenizer_path}")

        self._tokenizer = Tokenizer.from_file(str(tokenizer_path))
        self._tokenizer.enable_truncation(max_length=MAX_TOKENS)

        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, int(threads))
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        try:
            self._session = ort.InferenceSession(
                str(model_path),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:  # pragma: no cover - environment failure
            raise EncoderError(f"could not load {model_path.name}: {exc}") from exc

        self._input_names = {item.name for item in self._session.get_inputs()}
        dim = int(self._session.get_outputs()[0].shape[-1])
        if dim != VECTOR_DIM:
            raise EncoderError(f"model emits {dim}-d vectors, expected {VECTOR_DIM}")

    def encode(self, texts, *, batch_size: int = 16) -> np.ndarray:
        """Return ``(n, 384)`` float32 unit vectors."""
        if isinstance(texts, str):
            texts = [texts]
        texts = list(texts)
        if not texts:
            return np.zeros((0, VECTOR_DIM), dtype=np.float32)

        batches: list[np.ndarray] = []
        for start in range(0, len(texts), max(1, batch_size)):
            batch = texts[start : start + max(1, batch_size)]
            encodings = self._tokenizer.encode_batch(batch)
            length = max(1, max(len(enc.ids) for enc in encodings))
            ids = np.zeros((len(batch), length), dtype=np.int64)
            mask = np.zeros((len(batch), length), dtype=np.int64)
            types = np.zeros((len(batch), length), dtype=np.int64)
            for row, encoding in enumerate(encodings):
                size = min(len(encoding.ids), length)
                ids[row, :size] = encoding.ids[:size]
                mask[row, :size] = encoding.attention_mask[:size]
                types[row, :size] = encoding.type_ids[:size]

            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self._input_names:
                feeds["token_type_ids"] = types

            hidden = self._session.run(None, feeds)[0]
            weights = mask[..., None].astype(np.float32)
            summed = (hidden * weights).sum(axis=1)
            counts = np.clip(weights.sum(axis=1), 1e-9, None)
            pooled = summed / counts
            norms = np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
            batches.append((pooled / norms).astype(np.float32))

        return np.vstack(batches)


def cosine_scores(matrix: np.ndarray, vector: np.ndarray) -> np.ndarray:
    """Cosine similarity of one unit query against a unit matrix."""
    return matrix @ vector.astype(np.float32)
