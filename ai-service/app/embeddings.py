"""Text embeddings behind one interface: local ONNX model (default) or the OpenAI API.

Retrieval models are often asymmetric: BGE expects an instruction prefix on *queries*
but not on passages, so the interface separates the two.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, Protocol

import numpy as np

logger = logging.getLogger(__name__)


class EmbeddingError(Exception):
    pass


class Embedder(Protocol):
    name: str
    dimensions: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


# --- OpenAI API ---------------------------------------------------------------------------


def embed_texts(
    client: Any,
    texts: Sequence[str],
    *,
    model: str,
    dimensions: int,
    batch_size: int = 64,
) -> list[list[float]]:
    """Embed `texts` in batches via the OpenAI embeddings API, preserving input order.

    One request per batch instead of one per chunk: far fewer round trips and fewer
    rate-limit hits. text-embedding-3 models accept a `dimensions` parameter
    (Matryoshka training), so any vector size up to 1536 matches the DB column.
    """
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = list(texts[start : start + batch_size])
        response = client.embeddings.create(model=model, input=batch, dimensions=dimensions)
        # Each item carries the index of its input; sort rather than trust ordering.
        data = sorted(response.data, key=lambda item: item.index)
        if len(data) != len(batch):
            raise EmbeddingError(f"expected {len(batch)} embeddings, got {len(data)}")
        for item in data:
            if len(item.embedding) != dimensions:
                raise EmbeddingError(
                    f"embedding has {len(item.embedding)} dims, expected {dimensions}"
                )
            vectors.append(list(item.embedding))
    return vectors


class OpenAIEmbedder:
    def __init__(self, client: Any, *, model: str, dimensions: int, batch_size: int = 64) -> None:
        self._client = client
        self._model = model
        self.dimensions = dimensions
        self._batch_size = batch_size
        self.name = f"openai:{model}"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return embed_texts(
            self._client, texts, model=self._model, dimensions=self.dimensions,
            batch_size=self._batch_size,
        )  # fmt: skip

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


# --- local ONNX model ---------------------------------------------------------------------


class LocalEmbedder:
    """BGE sentence embeddings computed in-process with ONNX Runtime on CPU.

    Nothing leaves the service to be indexed: a privacy win over a hosted embeddings
    API, and no per-call cost or rate limit. bge-small-en-v1.5 (384 dims) runs in
    milliseconds per chunk on CPU; the int8 ONNX export is 32 MB and is baked into
    the Docker image at build time.
    """

    # BGE retrieval instruction: applied to queries only, not to passages.
    QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

    def __init__(
        self,
        repo_id: str,
        *,
        onnx_file: str,
        dimensions: int,
        batch_size: int = 32,
        max_length: int = 512,
    ) -> None:
        # Imported lazily: only this provider needs them.
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        model_path = hf_hub_download(repo_id, onnx_file)
        tokenizer_path = hf_hub_download(repo_id, "tokenizer.json")
        self._tokenizer = Tokenizer.from_file(tokenizer_path)
        self._tokenizer.enable_truncation(max_length=max_length)
        self._tokenizer.enable_padding()  # pad each batch to its longest input
        self._session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        self._inputs = {i.name for i in self._session.get_inputs()}
        self.dimensions = dimensions
        self._batch_size = batch_size
        self.name = f"local:{repo_id}"

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._encode(list(texts))

    def embed_query(self, text: str) -> list[float]:
        return self._encode([self.QUERY_INSTRUCTION + text])[0]

    def _encode(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            encodings = self._tokenizer.encode_batch(texts[start : start + self._batch_size])
            ids = np.array([e.ids for e in encodings], dtype=np.int64)
            feeds = {
                "input_ids": ids,
                "attention_mask": np.array([e.attention_mask for e in encodings], dtype=np.int64),
            }
            if "token_type_ids" in self._inputs:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self._session.run(None, feeds)[0]  # (batch, tokens, hidden)
            # BGE uses the [CLS] token as the sentence embedding, L2-normalised so that
            # cosine similarity == dot product.
            cls = hidden[:, 0, :]
            cls = cls / np.clip(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12, None)
            if cls.shape[1] != self.dimensions:
                raise EmbeddingError(
                    f"model produces {cls.shape[1]} dims but EMBEDDING_DIMENSIONS={self.dimensions}"
                )
            vectors.extend(cls.astype(np.float32).tolist())
        return vectors


def build_embedder(settings: Any) -> Embedder:
    if settings.embedding_provider == "local":
        return LocalEmbedder(
            settings.resolved_embedding_model,
            onnx_file=settings.local_embedding_onnx_file,
            dimensions=settings.embedding_dimensions,
            batch_size=settings.embedding_batch_size,
        )
    from openai import OpenAI

    client = OpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        timeout=settings.openai_timeout_seconds,
        max_retries=settings.openai_max_retries,
    )
    return OpenAIEmbedder(
        client,
        model=settings.resolved_embedding_model,
        dimensions=settings.embedding_dimensions,
        batch_size=settings.embedding_batch_size,
    )
