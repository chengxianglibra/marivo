"""Immutable terminal projections for the Session production read surface."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from typing_extensions import override

from marivo._kernel.render import Card, RenderableResult
from marivo._kernel.validation import has_exact_type
from marivo.analysis.model.frame_schema import FrameSchema
from marivo.analysis.model.pages import _BoundedPage
from marivo.analysis.model.receipts import invalid


def _identity(value: str) -> None:
    if (
        type(value) is not str
        or not value
        or len(value.encode()) > 4096
        or "\n" in value
        or "\r" in value
    ):
        raise invalid("invalid bounded runtime identity")


def _aware(value: datetime) -> None:
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise invalid("runtime timestamp must be timezone-aware")


def _count(value: int) -> None:
    if type(value) is not int or value < 0:
        raise invalid("runtime count must be a non-negative integer")


def _page_fields(items: tuple[object, ...], limit: int, has_more: bool, cursor: str | None) -> None:
    if type(items) is not tuple or type(limit) is not int or not 1 <= limit <= 100:
        raise invalid("invalid immutable page collection or limit")
    if not has_exact_type(has_more, bool) or len(items) > limit:
        raise invalid("invalid bounded page state")
    if cursor is not None and (type(cursor) is not str or not cursor or len(cursor) > 16_384):
        raise invalid("invalid bounded page cursor")
    if has_more != (cursor is not None):
        raise invalid("page continuation contradicts has_more")


@dataclass(frozen=True, repr=False, slots=True, kw_only=True)
class SessionSummary(RenderableResult):
    id: str
    name: str
    question: str | None
    timezone: str
    timezone_origin: Literal["explicit", "system"]
    created_at: datetime
    updated_at: datetime
    artifact_count: int
    semantic_version: str | None = None

    def __post_init__(self) -> None:
        _identity(self.id)
        _identity(self.name)
        _identity(self.timezone)
        if self.timezone_origin not in ("explicit", "system"):
            raise invalid("invalid Session timezone origin")
        _aware(self.created_at)
        _aware(self.updated_at)
        _count(self.artifact_count)

    @override
    def _repr_identity(self) -> str:
        return f"SessionSummary id={self.id} name={self.name}"[:256]

    @override
    def _card(self) -> Card:
        return (
            Card(
                identity=self._repr_identity(),
                available=(
                    ".show()",
                    *(
                        (f"mv.session.resume({self.id!r}).persisted_frames()",)
                        if self.artifact_count
                        else ()
                    ),
                ),
            )
            .field("question", self.question or "(none)")
            .field("timezone", f"{self.timezone} ({self.timezone_origin})")
            .field("created_at", self.created_at.isoformat())
            .field("updated_at", self.updated_at.isoformat())
            .field("artifacts", str(self.artifact_count))
            .field("semantic_version", self.semantic_version or "(not pinned)")
        )


@dataclass(frozen=True, repr=False, slots=True)
class SessionSummaryPage(_BoundedPage[SessionSummary]):
    """Bounded newest-updated-first Session summaries."""

    @override
    def __post_init__(self) -> None:
        _page_fields(self.items, self.limit, self.has_more, self.next_cursor)
        if any(type(value) is not SessionSummary for value in self.items):
            raise invalid("Session page contains an unregistered summary value")


@dataclass(frozen=True, repr=False, slots=True, kw_only=True)
class PersistedFrameSummary(RenderableResult):
    """One committed candidate; acquired from session.persisted_frames().items."""

    artifact_id: str
    committed_at: datetime
    description: str | None
    schema: FrameSchema

    def __post_init__(self) -> None:
        _identity(self.artifact_id)
        _aware(self.committed_at)
        if (self.description is not None and type(self.description) is not str) or type(
            self.schema
        ) is not FrameSchema:
            raise invalid("invalid saved Frame description or captured schema")

    @override
    def _repr_identity(self) -> str:
        return f"PersistedFrameSummary artifact_id={self.artifact_id}"[:256]

    @override
    def _card(self) -> Card:
        return (
            Card(identity=self._repr_identity(), available=(".schema", ".show()"))
            .field("committed_at", self.committed_at.isoformat())
            .field(
                "description",
                repr(self.description) if self.description is not None else "(not provided)",
            )
            .listing("outputs", self.schema.values)
            .listing("axes", (f"{axis.name} ({axis.role})" for axis in self.schema.axes))
        )


@dataclass(frozen=True, repr=False, slots=True)
class PersistedFrameSummaryPage(_BoundedPage[PersistedFrameSummary]):
    """Bounded newest-committed-first Frame candidates with captured structure."""

    @override
    def __post_init__(self) -> None:
        _page_fields(self.items, self.limit, self.has_more, self.next_cursor)
        if any(type(value) is not PersistedFrameSummary for value in self.items):
            raise invalid("Frame page contains an unregistered summary value")

    @override
    def _card(self) -> Card:
        card = Card(identity=self._repr_identity(), available=(".items", ".next_cursor", ".show()"))
        for item in self.items:
            card.field("artifact_id", item.artifact_id)
            card.field("committed_at", item.committed_at.isoformat())
            card.field(
                "description",
                repr(item.description) if item.description is not None else "(not provided)",
            )
            card.listing("outputs", item.schema.values)
            card.listing("axes", (f"{axis.name} ({axis.role})" for axis in item.schema.axes))
        if self.next_cursor is not None:
            card.field("next_cursor", self.next_cursor)
        return card


__all__: list[str] = []
