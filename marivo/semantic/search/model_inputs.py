"""Build compact, source-backed document inputs within a model's token budget."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from marivo.semantic.search.documents import _terms

if TYPE_CHECKING:
    from collections.abc import Callable

    from marivo.semantic.search.models import SearchDocument


MODEL_PROJECTION_VERSION = "budgeted-search-document-v1"


@dataclass(frozen=True)
class PackedModelInput:
    text: str
    tokens: int
    omitted_dependencies: tuple[str, ...] = ()


_Block = tuple[str, str]


def _dependency_blocks(document: SearchDocument, query: str) -> tuple[_Block, ...]:
    fields = dict(document.fields)
    dependencies = tuple(
        (label, fields[label].strip()) for label in document.model_hints.dependency_labels
    )
    if query:
        terms = set(_terms(query))
        dependencies = tuple(
            sorted(dependencies, key=lambda item: -len(terms.intersection(_terms(item[1]))))
        )
    return tuple((label, f"Input: {text}") for label, text in dependencies)


def _blocks(document: SearchDocument, query: str) -> tuple[str, tuple[_Block, ...]]:
    fields = tuple((label, value.strip()) for label, value in document.fields if value.strip())
    defined = any(label == "business_definition" for label, _ in fields)
    core = "\n".join(
        (
            f"{document.kind.replace('_', ' ')} {document.name.replace('_', ' ')}",
            *(text for label, text in fields if label in {"business_definition", "guardrail"}),
        )
    )
    qualifiers = tuple(
        (label, f"{label.capitalize()}: {text}")
        for label, text in fields
        if label in {"condition", "unit"}
    ) + tuple(
        ("time_binding", f"Time: {clock}") for clock in document.model_hints.contribution_clocks
    )
    fallback = tuple(
        (label, f"Calculation: {text}")
        for label, text in fields
        if not defined and label in {"formula", "expression"}
    )
    context = tuple(
        (label, text)
        for slot in ("domain.business_definition", "alias")
        for label, text in fields
        if label == slot
    )
    return core, tuple(
        dict.fromkeys((*qualifiers, *fallback, *_dependency_blocks(document, query), *context))
    )


def pack_model_input(
    document: SearchDocument,
    measure: Callable[[str], int],
    max_tokens: int,
    *,
    prefix: str = "",
    query: str = "",
) -> PackedModelInput:
    """Keep the core whole and admit optional blocks that fit the actual model input."""
    core, blocks = _blocks(document, query)
    text = prefix + core
    tokens = measure(text)
    if tokens > max_tokens or not blocks:
        return PackedModelInput(text, tokens)

    full_text = "\n".join((text, *(value for _, value in blocks)))
    full_tokens = measure(full_text)
    if full_tokens <= max_tokens:
        return PackedModelInput(full_text, full_tokens)

    omitted: list[str] = []
    for label, value in blocks:
        candidate = f"{text}\n{value}"
        candidate_tokens = measure(candidate)
        if candidate_tokens <= max_tokens:
            text = candidate
            tokens = candidate_tokens
        elif label.startswith("dependency."):
            omitted.append(label)
    return PackedModelInput(text, tokens, tuple(omitted))
