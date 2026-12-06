"""Optional typed ontology guidance layered over Marivo semantic identities."""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

from marivo.ontology import errors as errors

if TYPE_CHECKING:
    from marivo.ontology._public import OntologyCatalog as OntologyCatalog
    from marivo.ontology._public import SemanticEdgeRef as SemanticEdgeRef
    from marivo.ontology._public import influences as influences
    from marivo.ontology._public import load as load
    from marivo.ontology._public import related_to as related_to

__all__ = [
    "OntologyCatalog",
    "SemanticEdgeRef",
    "errors",
    "influences",
    "load",
    "related_to",
]


if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        """Resolve one deferred ontology export on first access."""
        if name not in __all__:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return getattr(_initialize_public(), name)


def _initialize_public() -> ModuleType:
    """Load the ontology facade only when a deferred export is requested."""
    return import_module("marivo.ontology._public")


def __dir__() -> list[str]:
    """Expose the deliberate ontology public surface without loading it."""
    return sorted(__all__)
