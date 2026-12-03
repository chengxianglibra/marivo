Marivo project read service
===========================

Save an AnalysisFrame with :meth:`marivo.analysis.AnalysisFrame.persist` and export
its fixed identity through ``saved.ref.to_dict()``. Save a plain pandas table with
:func:`marivo.analysis.persist_dataframe`; no Analysis Session or HTTP service is
required for table persistence. Keep the service connection separately.

Read a saved table locally with :func:`marivo.analysis.read_dataframe`, passing
only the reference object or its original ``to_dict()`` dictionary. The v2
reference captures the absolute ``project_root`` and ``result_id``; working
directory and project discovery do not affect reads. The captured path must be
accessible locally; there is no location override or relocation fallback.
:class:`marivo.analysis.DataFrameResult` contains the exact reference,
UTC save time, logical row count and ordered Arrow schema. Its ``to_pandas()``
returns an independent complete table with Arrow-backed types, empty attrs and a
default RangeIndex. No Session, Catalog, sources, HTTP dependencies or state
creation are involved. Files close before return. Memory grows with the complete
result; reads never recompute missing or corrupt snapshots.

Install ``marivo[api]`` for HTTP and configure ``MARIVO_API_TOKEN``.

.. code-block:: sh

   marivo serve --project-root /path/to/project --port 0

The JSON readiness receipt reports ``api_version: 2``. All business requests use
Bearer authentication. ``GET /v2/openapi.json`` owns complete protocol schemas.
Read Frames with ``/v2/stores/{store_id}/sessions/{session_id}/frames/{artifact_id}``
and tables with ``/v2/dataframes/{result_id}``. The Store identity must match.
``GET /v2/info``, ``GET /v2/sessions`` and
``GET /v2/sessions/{session_id}/frames`` provide status and saved-result discovery.

Fixed-result reads return complete data or an error, preserve exact numeric/time/null
values and never execute producers, load the Catalog or query sources. Tables
retain physical schema and data; Frames additionally retain semantic metadata.
The plugin owns reports, text and refresh execution.

Browse current semantic summaries with ``GET /v2/semantic/objects``. Add an
optional URL-encoded UTF-8 ``query`` with at most 512 decoded printable characters
and at least one non-whitespace character. Optional ``kind`` and ``domain``
filters apply before ranking. Text searches share the Python Catalog ranking.
Exact canonical IDs and paths rank first, followed by complete declared aliases
and then ordinary relevance hits. Browse and search use the same summary response.

Text search defaults to lexical. For hybrid search, configure
``[semantic.search]`` and ``[semantic.search.relevance]`` in the project, install
``marivo[semantic-search]`` and prepare the pinned models locally. Hybrid
models load on demand. A failed text search returns ``422 catalog_search_failed``.
``GET /v2/info`` reports snapshot readiness and the captured mode in
``catalog.search``.

Pass ``next_cursor`` as ``cursor`` with the same query, filters and ``limit``
(1 through 100, default 20). An invalid cursor returns ``409 invalid_cursor``.
A text cursor requires the same search configuration and intact cached ranking.

Read details with ``GET /v2/semantic/objects/{id}`` and navigate links with
``GET /v2/semantic/objects/{id}/related?relation=dependencies`` or ``dependents``.
Use canonical ``kind:path`` identities, URL-encoded in paths. Details retain business
context, formulas, units, time bindings and project-relative provenance while
omitting connection fields and file/HTTP source locations.
For an exact ``datasource:<name>`` identity,
``GET /v2/semantic/objects/{id}/datasource-properties`` exposes approved literal
settings and declared credential references to callers with the project token.
``env_refs`` maps credential fields to their exact ``md.env(...)`` lookup names
without resolving credential values. It is ``{}`` when the datasource declares
no references.

The service loads the Catalog in a fresh interpreter without querying business
sources. ``GET /v2/info`` reports its load status. Send an empty body to
``POST /v2/semantic/reload`` to atomically replace the snapshot and its search
settings. Failure retains the previous snapshot. An active load returns
``409 catalog_load_in_progress``. Reload leaves saved results intact.
No script endpoints, current-result aliases or HTTP v1
compatibility routes are provided.

TLS, exact-origin CORS, response budgets and read deadlines are configured through
``marivo serve --help``. Native Help is ``analysis.results.service.http``.
The `result service guide <https://marivo.io/docs/latest/reference/read-service/>`_
contains deployment, retention and value-encoding details.
