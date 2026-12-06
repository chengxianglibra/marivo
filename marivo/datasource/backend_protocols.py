"""Backend capability protocols shared by declarations and runtime reads."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import ibis.expr.types as ir


class TableLookupBackend(Protocol):
    """Backend capability required by catalog-backed table sources."""

    def table(
        self,
        name: str,
        /,
        *,
        database: str | tuple[str, ...] | None = None,
    ) -> ir.Table: ...
