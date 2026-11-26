"""Named Session lifecycle and bounded retained metadata reads."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from sqlite3 import Error as SQLiteError

from marivo._kernel.config import PROJECT_MANIFEST, load_project_config
from marivo._kernel.project import resolve_project_root
from marivo._kernel.timezones import same_timezone
from marivo._kernel.validation import is_instance, nonblank_text, trimmed_text
from marivo.analysis.errors import (
    AnalysisRepair,
    SessionAlreadyExistsError,
    SessionStateError,
)
from marivo.analysis.materialization.admission import DatasetRuntime
from marivo.analysis.materialization.layout import MaterializationLayout
from marivo.analysis.materialization.prior_generations import warn_prior_generations
from marivo.analysis.materialization.reconciliation import reconcile_session
from marivo.analysis.materialization.store import SessionStore
from marivo.analysis.materialization.terminal_store import requested_manifest
from marivo.analysis.materialization.writer_guard import session_writer_guard
from marivo.analysis.model.errors import DatasetConstructionError
from marivo.analysis.model.execution_errors import IntegrityError
from marivo.analysis.model.result_reference import (
    FrameReference,
    make_frame_reference,
    request_key_digest,
)
from marivo.analysis.session import _lazy_history
from marivo.analysis.session._lazy_read_model import SessionSummary, SessionSummaryPage
from marivo.analysis.session._lazy_runtime_reads import page_after
from marivo.analysis.session.core import Session, session_from_runtime
from marivo.analysis.timezone import resolve_timezone
from marivo.introspection.live.model import LiveHelpTarget
from marivo.telemetry import traced

__all__ = ["find_frame_reference", "get_or_create", "inspect", "recent", "resume"]


def _invalid(expected: str, received: str) -> DatasetConstructionError:
    return DatasetConstructionError(
        expected=expected,
        received=received,
        repair="Inspect mv.session.recent() for identities, or create a new named Session with mv.session.get_or_create(name).",
        location="session.identity",
    )


def _validate_project_manifest(root: Path) -> None:

    try:
        load_project_config(root)
    except (OSError, ValueError) as exc:
        raise SessionStateError(
            message="The project manifest cannot configure a Session.",
            expected="a valid project configuration",
            received=str(exc),
            location=str(root / PROJECT_MANIFEST),
            repair=AnalysisRepair(
                kind="retry",
                action="Repair marivo.toml, then create or resume the named Session.",
                help_target=LiveHelpTarget(
                    surface="analysis", canonical_id="session.get_or_create"
                ),
            ),
        ) from exc


@traced(surface="analysis", operation="session.get_or_create")
def get_or_create(
    name: str,
    *,
    question: str | None = None,
    timezone: str | None = None,
    domains: str | Sequence[str] | None = None,
) -> Session:
    """Create a named Session or recover the same exact project-local name.

    Args:
        name: Nonempty exact Session name without surrounding whitespace. To recover
            an existing Session, use mv.session.get_or_create(name) with no other
            arguments to retain the saved question, timezone and domains.
        question: Creation-time description; a non-None value must match on recovery.
        timezone: Creation-time IANA or explicit UTC-offset timezone; a non-None
            value must match the saved normalized name on recovery.
        domains: Creation-time domain name or nonempty sequence; a non-None value
            must match the saved sorted, deduplicated scope on recovery.

    Returns: The new or recovered Session with its frozen context.
    Example: ``session = mv.session.get_or_create('revenue-review', timezone='UTC')``.
    Constraints: None means unspecified: use creation defaults for a new name and retain saved values for an existing name. No current Session is set; saved question, timezone and domains are never rewritten. A recovery with no pending work leaves updated_at unchanged. Explicit conflicts raise SessionStateError before recovery. Recovery uses the same writer guard as resume and never replays sources. Earlier Stores remain independent and unchanged; creation may initialize the current generation in the same project. Older Store paths trigger one warning per observed set per process, without reading or migrating them.
    """
    if not trimmed_text(name):
        raise _invalid(
            "a nonempty exact Session name without surrounding whitespace", "empty or invalid name"
        )
    if question is not None and not isinstance(question, str):
        raise _invalid("a question string or None", "invalid question")
    root = resolve_project_root()
    _validate_project_manifest(root)
    selected_domains = None
    if domains is not None:
        names = (domains,) if isinstance(domains, str) else domains
        if (
            not is_instance(names, Sequence)
            or not names
            or any(not trimmed_text(name) for name in names)
        ):
            raise SessionStateError(
                message="domains must be a nonempty exact domain name or sequence of names.",
                expected="one exact domain name or a nonempty sequence",
                received=repr(domains),
                location="mv.session.get_or_create(domains=...)",
                hint="Pass exact domain names without surrounding whitespace.",
            )
        selected_domains = tuple(sorted(set(names)))
    store = SessionStore.find_existing(root)
    warn_prior_generations(MaterializationLayout(root))
    record = None if store is None else store.session_by_name(name)
    if record is None:
        try:
            runtime = DatasetRuntime.create(
                root, name, question=question, timezone=timezone, domains=selected_domains
            )
            return session_from_runtime(runtime)
        except SessionAlreadyExistsError:
            # Another creator won the unique-name transaction; recover that identity.
            record = SessionStore.open_existing(root).session_by_name(name)
            if record is None:
                raise
    selected_timezone = timezone
    if timezone is not None:
        selected_timezone = resolve_timezone(timezone).name
    configuration: tuple[tuple[str, object, object], ...] = (
        ("question", question, record.question),
        ("timezone", selected_timezone, record.report_timezone_name),
        ("domains", selected_domains, record.domains),
    )
    for field, requested, saved in configuration:
        matches = (
            same_timezone(selected_timezone, record.report_timezone_name)
            if field == "timezone" and selected_timezone is not None
            else requested == saved
        )
        if requested is not None and not matches:
            raise SessionStateError(
                message="Explicit Session configuration conflicts with the saved context.",
                expected=f"saved {field}: {saved!r}",
                received=f"requested {field}: {requested!r}",
                location=f"mv.session.get_or_create({field}=...)",
                context={"session_id": record.session_ref, "field": field},
                repair=AnalysisRepair(
                    kind="retry",
                    action="Omit the conflicting configuration to retain saved values, pass the saved value, or create a new Session with a unique name.",
                    help_target=LiveHelpTarget(
                        surface="analysis", canonical_id="session.get_or_create"
                    ),
                    snippet=f"session = mv.session.get_or_create({name!r}, timezone={record.report_timezone_name!r})"
                    if field == "timezone"
                    else None,
                    candidates=(record.session_ref,),
                ),
            )
    return _resume(record.session_ref, help_target="session.get_or_create")


@traced(surface="analysis", operation="session.resume")
def resume(session_id: str) -> Session:
    """Recover one existing Session by its exact immutable ID.

    Args: session_id: Existing Session ID returned by get_or_create or recent.
    Returns: The recovered Session with its saved context.
    Example: ``session = mv.session.resume(session_id)``.
    Constraints: Never creates identity or loads current semantics and sources. An absent current Store or missing ID raises SessionNotFoundError; retained older Stores provide repair guidance without asserting ID ownership.
    """
    return _resume(session_id, help_target="session.resume")


def _resume(session_id: str, *, help_target: str) -> Session:

    if not nonblank_text(session_id):
        raise _invalid("an exact existing Session ID", "empty or invalid identity")
    root = resolve_project_root()
    store = SessionStore.find_existing(root)
    if store is None:
        raise _lazy_history.not_found(
            MaterializationLayout(root), session_id, location="mv.session.resume(session_id)"
        )
    record = store.session(session_id)
    if record is None:
        raise _lazy_history.not_found(
            store.layout,
            session_id,
            location="mv.session.resume(session_id)",
            candidates=tuple(
                item.id for item in _lazy_history.recent(store, limit=10, after=None).items
            ),
        )
    runtime = DatasetRuntime.open(root, session_id)
    with session_writer_guard(
        store.layout.lock_path(session_id), session_ref=session_id, help_target=help_target
    ):
        reconcile_session(store, session_id, event=runtime.recovery_event)
    return session_from_runtime(runtime)


def recent(*, limit: int = 20, cursor: str | None = None) -> SessionSummaryPage:
    """Read a bounded page of existing Sessions.

    Args:
        limit: Page size from 1 through 100.
        cursor: The previous page's next_cursor, or None.
    Returns: A newest-first SessionSummaryPage, empty when the current-generation Store is absent.
    Example: ``mv.session.recent(limit=5).show()``.
    Constraints: History reads do not create a Store, activate or recover Sessions. Results include only the current generation; older Store paths trigger one warning per observed set per process without opening those databases. An invalid current Store still raises.
    """

    after = page_after(limit, cursor)
    root = resolve_project_root()
    store = SessionStore.find_existing(root)
    warn_prior_generations(MaterializationLayout(root))
    if store is None:
        return SessionSummaryPage(items=(), limit=limit, has_more=False, next_cursor=None)
    return _lazy_history.recent(
        store,
        limit=limit,
        after=after,
    )


def inspect(session_id: str) -> SessionSummary:
    """Read one existing Session summary without recovery.

    Args:
        session_id: Exact existing Session ID.
    Returns: The immutable SessionSummary with basic metadata and Artifact count.
    Example: ``mv.session.inspect(session_id).show()``.
    Constraints: Reads no result identities, result rows or current datasource state. An absent current Store or missing ID raises SessionNotFoundError; retained older Stores provide repair guidance without asserting ID ownership.
    """

    root = resolve_project_root()
    store = SessionStore.find_existing(root)
    if store is None:
        raise _lazy_history.not_found(
            MaterializationLayout(root), session_id, location="session.inspect"
        )
    return _lazy_history.inspect(store, session_id)


def find_frame_reference(session_id: str, request_key: str) -> FrameReference | None:
    """Find the committed Frame reference for one request in an existing Session.

    Args:
        session_id: Exact existing Session ID in the selected project Store.
        request_key: Nonempty UTF-8 string supplied to frame.persist.

    Returns:
        The fixed FrameReference, or None when this key has no commit in the Session.

    Example: ``reference = mv.session.find_frame_reference(session_id, request_key)``.

    Constraints: Uses read-only SQLite metadata transactions without a writer guard
    or recovery. SQLite may open WAL coordination files. A missing Session or Store
    raises SessionNotFoundError; storage failures raise AnalysisError.
    """
    target = "session.find_frame_reference"
    if not nonblank_text(session_id):
        raise _invalid("an exact existing Session ID", "empty or invalid identity")
    digest = request_key_digest(request_key, target=target)
    root = resolve_project_root()
    try:
        store = SessionStore.find_existing(root)
        if store is None or store.session(session_id) is None:
            raise _lazy_history.not_found(MaterializationLayout(root), session_id, location=target)
    except (OSError, SQLiteError):
        raise IntegrityError(
            expected="read access to the existing Session Store",
            received="Session metadata is unavailable",
            repair="Restore access to the exact Store before looking up the same request again.",
            stage="request_lookup",
            help_target=target,
        ) from None
    value = requested_manifest(store, session_id, digest)
    return (
        None
        if value is None
        else make_frame_reference(store.store_id, session_id, value.artifact_id)
    )
