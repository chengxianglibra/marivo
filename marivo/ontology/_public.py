"""Eager ontology public exports, loaded on first public attribute access."""

from marivo.ontology._authoring import influences as influences
from marivo.ontology._authoring import related_to as related_to
from marivo.ontology.catalog import OntologyCatalog as OntologyCatalog
from marivo.ontology.catalog import load as load
from marivo.ontology.types import SemanticEdgeRef as SemanticEdgeRef

__all__ = [
    "OntologyCatalog",
    "SemanticEdgeRef",
    "influences",
    "load",
    "related_to",
]
