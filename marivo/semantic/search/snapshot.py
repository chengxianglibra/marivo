"""The immutable search state shared by Python and the read service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from marivo.semantic.search.catalog_search import search_documents
from marivo.semantic.search.models import SearchConfig, SearchDocument, SearchResult

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class CatalogSearchSnapshot:
    definition_fingerprint: str
    config: SearchConfig
    documents: tuple[SearchDocument, ...]

    def search(
        self,
        workspace_dir: Path,
        query: str,
        *,
        kind: str | None,
        domain: str | None,
        entity: str | None,
        limit: int,
        cursor: str | None,
    ) -> SearchResult:
        return search_documents(
            self.documents,
            workspace_dir=workspace_dir,
            snapshot=self.definition_fingerprint,
            query=query,
            kind=kind,
            domain=domain,
            entity=entity,
            limit=limit,
            cursor=cursor,
            config=self.config,
        )
