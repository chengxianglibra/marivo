"""Local-only optional model boundary and rebuildable vector cache."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt

from marivo._kernel.validation import is_instance
from marivo.semantic.errors import CatalogSearchError
from marivo.semantic.search.cache import (
    _atomic_json,
    _digest,
    _read_json,
)
from marivo.semantic.search.model_inputs import (
    MODEL_PROJECTION_VERSION,
    PackedModelInput,
    pack_model_input,
)
from marivo.semantic.search.models import (
    HybridSearchConfig,
    LocalReranker,
    SearchDocument,
)
from marivo.semantic.search.protocol import rank_similarity, valid_embedding_shape
from marivo.semantic.search.settings import _hub_model_id


class _Tokenizer(Protocol):
    @property
    def model_max_length(self) -> int: ...

    def __call__(
        self,
        text: list[str],
        text_pair: list[str] | None = None,
        *,
        truncation: bool,
        return_attention_mask: bool,
        verbose: bool,
    ) -> Mapping[str, object]: ...


class _Encoder(Protocol):
    max_seq_length: int | None
    tokenizer: _Tokenizer

    def encode(
        self,
        sentences: list[str],
        *,
        batch_size: int,
        normalize_embeddings: bool,
        convert_to_numpy: bool,
        show_progress_bar: bool,
    ) -> npt.NDArray[np.float32]: ...


class _EncoderFactory(Protocol):
    def __call__(
        self,
        model_name_or_path: str,
        *,
        revision: str,
        local_files_only: bool,
        trust_remote_code: bool,
        device: str,
    ) -> _Encoder: ...


class _CrossEncoder(Protocol):
    tokenizer: _Tokenizer

    def predict(
        self,
        sentences: list[list[str]],
        *,
        convert_to_numpy: bool,
        show_progress_bar: bool,
    ) -> npt.NDArray[np.float32]: ...


class _CrossEncoderFactory(Protocol):
    def __call__(
        self,
        model_name_or_path: str,
        *,
        revision: str,
        local_files_only: bool,
        trust_remote_code: bool,
        device: str,
    ) -> _CrossEncoder: ...


@runtime_checkable
class _PromptedModel(Protocol):
    @property
    def default_prompt_name(self) -> str | None: ...

    @property
    def prompts(self) -> Mapping[str, str]: ...


def _failure(stage: str, config: HybridSearchConfig, received: str) -> CatalogSearchError:
    reranker = (
        f"; reranker={config.reranker.model}@{config.reranker.revision}"
        if isinstance(config.reranker, LocalReranker)
        else ""
    )
    return CatalogSearchError(
        stage=stage,
        message=f"Configured hybrid Catalog search failed during {stage}.",
        expected="an installed semantic-search runtime, locally prepared fixed model revision, and complete finite model outputs within the configured token limit",
        received=received,
        action="Install marivo[semantic-search], explicitly prepare the configured model revision in the local Hugging Face cache, or correct the model/input configuration and reload. Hybrid search does not fall back to lexical.",
        configuration=f"{config.embedding_model}@{config.embedding_revision}; calibration={config.calibration_id}{reranker}",
    )


@lru_cache(maxsize=4)
def _load_encoder(model: str, revision: str) -> _Encoder:
    _hub_model_id(model)
    if TYPE_CHECKING:
        encoder: _EncoderFactory
    else:
        from sentence_transformers import SentenceTransformer  # noqa: PLC0415 - Optional semantic-search runtime.

        encoder = SentenceTransformer

    return encoder(
        model, revision=revision, local_files_only=True, trust_remote_code=False, device="cpu"
    )


@lru_cache(maxsize=2)
def _load_reranker(model: str, revision: str) -> _CrossEncoder:
    _hub_model_id(model)
    if TYPE_CHECKING:
        reranker: _CrossEncoderFactory
    else:
        from sentence_transformers import CrossEncoder  # noqa: PLC0415 - Optional semantic-search runtime.

        reranker = CrossEncoder

    return reranker(
        model,
        revision=revision,
        local_files_only=True,
        trust_remote_code=False,
        device="cpu",
    )


def _default_model_prompt(model: _Encoder | _CrossEncoder) -> str:
    # Prompt support varies with the optional runtime. Text prediction applies
    # the model's default prompt to the query side of a pair.
    if isinstance(model, _PromptedModel) and model.default_prompt_name is not None:
        return model.prompts.get(model.default_prompt_name, "")
    return ""


def _token_length(
    tokenizer: _Tokenizer,
    text: str,
    *,
    config: HybridSearchConfig,
    pair: str | None = None,
) -> int:
    result = tokenizer(
        [text],
        text_pair=None if pair is None else [pair],
        truncation=False,
        return_attention_mask=False,
        verbose=False,
    )
    ids = result.get("input_ids")
    if not isinstance(ids, list) or len(ids) != 1:
        raise _failure(
            "tokenization", config, "tokenizer did not return one input_ids sequence per input"
        )
    sequence = ids[0]
    if not isinstance(sequence, list) or any(not isinstance(token, int) for token in sequence):
        raise _failure("tokenization", config, "tokenizer returned invalid input_ids")
    return len(sequence)


def _require_budget(identity: str, tokens: int, limit: int, model: str, repair: str) -> None:
    if tokens > limit:
        raise CatalogSearchError(
            stage="input_length",
            message="Required search text exceeds the model input budget.",
            expected=f"at most {limit} tokens including prefixes and special tokens",
            received=f"{identity}: {tokens} tokens",
            action=repair,
            configuration=model,
        )


def _vectors(raw: object, count: int, config: HybridSearchConfig) -> tuple[tuple[float, ...], ...]:
    if not isinstance(raw, np.ndarray) or not valid_embedding_shape(raw.shape, count):
        raise _failure(
            "encoding",
            config,
            "embedding output must have shape (input_count, positive_dimensions)",
        )
    rows: list[tuple[float, ...]] = []
    for array in raw:
        values = tuple(float(value) for value in array)
        norm = math.sqrt(sum(value * value for value in values))
        if not math.isfinite(norm) or norm <= 0.0:
            raise _failure(
                "encoding", config, "embedding output contains a non-finite or zero vector"
            )
        rows.append(tuple(value / norm for value in values))
    return tuple(rows)


class SentenceTransformerBackend:
    """Use one pinned local encoder with Catalog's existing scalar normalization."""

    def __init__(self, config: HybridSearchConfig, encoder: _Encoder, batch_size: int) -> None:
        self._config = config
        self._encoder = encoder
        self._batch_size = batch_size
        self.prompt = _default_model_prompt(encoder)
        self._dimensions: int | None = None

    @property
    def model_fingerprint(self) -> str:
        return f"{self._config.embedding_model}@{self._config.embedding_revision}"

    @property
    def dimensions(self) -> int | None:
        return self._dimensions

    @property
    def max_tokens(self) -> int:
        limit = self._encoder.max_seq_length or self._encoder.tokenizer.model_max_length
        return min(self._config.max_tokens, limit)

    def token_length(self, text: str) -> int:
        return _token_length(self._encoder.tokenizer, self.prompt + text, config=self._config)

    def encode_texts(self, texts: list[str]) -> tuple[tuple[float, ...], ...]:
        raw = self._encoder.encode(
            texts,
            batch_size=self._batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        vectors = _vectors(raw, len(texts), self._config)
        if vectors:
            self._dimensions = len(vectors[0])
        return vectors


def _cached_vector(path: Path) -> tuple[float, ...] | None:
    try:
        raw = _read_json(path)
        if not isinstance(raw, list) or not raw:
            return None
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in raw
        ):
            return None
        values = tuple(float(value) for value in raw if isinstance(value, (int, float)))
        norm = math.sqrt(sum(value * value for value in values))
        return values if abs(norm - 1.0) < 1e-5 else None
    except (OSError, ValueError):
        return None


def _index_vectors(
    path: Path, allowed: set[str], vector_dir: Path
) -> dict[str, tuple[float, ...]] | None:
    try:
        raw = _read_json(path)
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("key") != path.stem:
        return None
    members = raw.get("members")
    if not isinstance(members, dict) or members.keys() != allowed:
        return None
    if any(
        not isinstance(key, str) or re.fullmatch(r"[0-9a-f]{64}", key) is None
        for key in members.values()
    ) or raw.get("digest") != _digest(members):
        return None
    vectors: dict[str, tuple[float, ...]] = {}
    for identity, key in members.items():
        vector = _cached_vector(vector_dir / f"{key}.json")
        if vector is None:
            return None
        vectors[identity] = vector
    return vectors


def _pack_embedding(
    document: SearchDocument, encoder: SentenceTransformerBackend, config: HybridSearchConfig
) -> PackedModelInput:
    packed = pack_model_input(
        document,
        encoder.token_length,
        encoder.max_tokens,
        prefix=config.document_prefix,
    )
    _require_budget(
        document.id,
        packed.tokens,
        encoder.max_tokens,
        encoder.model_fingerprint,
        "Shorten this object's business definition or guardrails, use a shorter document prefix, "
        "or use a model and max_tokens setting that support the required text. Then reload and search again.",
    )
    return packed


def _document_vectors(
    documents: tuple[SearchDocument, ...],
    encoder: SentenceTransformerBackend,
    config: HybridSearchConfig,
    vector_dir: Path,
    encoding: Mapping[str, str | int],
) -> tuple[dict[str, tuple[float, ...]], dict[str, object]]:
    members: dict[str, str] = {}
    omitted_dependencies: dict[str, tuple[str, ...]] = {}
    vectors: dict[str, tuple[float, ...]] = {}
    for offset in range(0, len(documents), config.batch_size):
        batch = documents[offset : offset + config.batch_size]
        missing: dict[str, str] = {}
        for document in batch:
            packed = _pack_embedding(document, encoder, config)
            key = _digest({"encoding": encoding, "text": packed.text})
            members[document.id] = key
            if packed.omitted_dependencies:
                omitted_dependencies[document.id] = packed.omitted_dependencies
            if key in vectors or key in missing:
                continue
            cached = _cached_vector(vector_dir / f"{key}.json")
            if cached is None:
                missing[key] = packed.text
            else:
                vectors[key] = cached
        if missing:
            encoded = encoder.encode_texts(list(missing.values()))
            for key, vector in zip(missing, encoded, strict=True):
                vectors[key] = vector
                _atomic_json(vector_dir / f"{key}.json", vector)
    return (
        {identity: vectors[key] for identity, key in members.items()},
        {
            "members": members,
            "digest": _digest(members),
            "omitted_dependencies": omitted_dependencies,
        },
    )


def vector_search(
    documents: tuple[SearchDocument, ...],
    query: str,
    *,
    workspace_dir: Path,
    snapshot: str,
    config: HybridSearchConfig,
) -> tuple[tuple[str, float], ...]:
    """Score the complete filtered matrix for recall and fused-union gating.

    The caller applies the fixed vector recall window separately. Keeping every
    scalar allows lexical-only candidates to receive the same relevance gate.
    """
    if not documents:
        return ()
    cache = workspace_dir / ".marivo/semantic/search"
    try:
        model = _load_encoder(config.embedding_model, config.embedding_revision)
        encoder = SentenceTransformerBackend(config, model, config.batch_size)
        query_text = config.query_prefix + query
        _require_budget(
            "query",
            encoder.token_length(query_text),
            encoder.max_tokens,
            encoder.model_fingerprint,
            "Shorten the query or query prefix, or choose a model and max_tokens setting "
            "that support the query length. Then search again.",
        )
        encoding: dict[str, str | int] = {
            "model": config.embedding_model,
            "revision": config.embedding_revision,
            "document_prefix": config.document_prefix,
            "model_prompt": encoder.prompt,
            "max_tokens": encoder.max_tokens,
            "normalization": "l2-float32-v1",
            "embedding_projection": MODEL_PROJECTION_VERSION,
        }
        index_key = _digest(
            {
                "snapshot": snapshot,
                "documents": [asdict(item) for item in documents],
                "encoding": encoding,
            }
        )
        index_path = cache / "indices" / f"{index_key}.json"
        vector_dir = cache / "vectors"
        vectors = _index_vectors(index_path, {item.id for item in documents}, vector_dir)
        manifest = None
        if vectors is None:
            vectors, manifest = _document_vectors(documents, encoder, config, vector_dir, encoding)
        query_vector = encoder.encode_texts([query_text])[0]
        dimensions = {len(vector) for vector in vectors.values()}
        if dimensions != {encoder.dimensions}:
            raise _failure("index", config, "cached document and query vector dimensions differ")
        # No manifest exists until every current member and query has encoded.
        if manifest is not None:
            _atomic_json(
                index_path,
                {
                    **manifest,
                    "key": index_key,
                    "snapshot": snapshot,
                    "encoding": encoding,
                    "dimension": len(query_vector),
                },
            )
        return rank_similarity(
            (identity, sum(left * right for left, right in zip(vector, query_vector, strict=True)))
            for identity, vector in vectors.items()
        )
    except CatalogSearchError:
        raise
    except Exception as exc:
        # External model runtimes raise provider-specific exception families.
        # Preserve stage/configuration and never publish an incomplete ranking.
        raise _failure("embedding", config, f"{type(exc).__name__}: {exc}") from exc


def rerank_documents(
    query: str, documents: tuple[SearchDocument, ...], config: HybridSearchConfig
) -> dict[str, float]:
    """Rerank the whole fused union; failure rejects the complete search."""
    settings = config.reranker
    if not isinstance(settings, LocalReranker):
        return {}
    try:
        reranker = _load_reranker(settings.model, settings.revision)
        tokenizer = reranker.tokenizer
        max_tokens = min(settings.max_tokens, tokenizer.model_max_length)
        prompted_query = _default_model_prompt(reranker) + query
        texts: list[str] = []
        for document in documents:
            packed = pack_model_input(
                document,
                lambda text: _token_length(tokenizer, prompted_query, config=config, pair=text),
                max_tokens,
                query=query,
            )
            _require_budget(
                document.id,
                packed.tokens,
                max_tokens,
                f"{settings.model}@{settings.revision}",
                "Shorten the query or this object's business definition or guardrails, or "
                "configure a reranker that supports the required pair length. Then search again.",
            )
            texts.append(packed.text)
        raw = reranker.predict(
            [[query, text] for text in texts], convert_to_numpy=True, show_progress_bar=False
        )
        if (
            not is_instance(raw, np.ndarray)
            or raw.shape != (len(documents),)
            or not np.isfinite(raw).all()
        ):
            raise _failure(
                "reranking", config, "reranker must return one finite scalar per candidate"
            )
        return {document.id: float(score) for document, score in zip(documents, raw, strict=True)}
    except CatalogSearchError:
        raise
    except Exception as exc:
        raise _failure("reranking", config, f"{type(exc).__name__}: {exc}") from exc
