marivo.datasource
=================

.. currentmodule:: marivo.datasource

.. automodule:: marivo.datasource
   :no-members:

Registration & lifecycle
------------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   register
   DatasourceSpec
   DuckDBSpec
   TrinoSpec
   MySQLSpec
   PostgresSpec
   ClickHouseSpec
   load
   remove
   credential_scope
   CredentialRequest
   CredentialResolver
   SecretValue
   DatasourceCredentialError
   DatasourceCredentialScopeError

Source constructors
-------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   csv
   source_param
   json
   parquet
   duckdb
   postgres
   mysql
   clickhouse
   trino
   table

All five constructors and Specs accept ``wall_clock_timezone=None``. A declared
IANA name or fixed offset is normalized and stored separately from connection
``fields`` and ``env_refs``. It supplies undeclared naive/encoded wall clocks and
business dates in Semantic, and leaves physical instants unchanged. No reader or
host timezone supplies missing source meaning. Trino has no public ``timezone``
parameter; its private UTC setting only stabilizes transport.

Credential references and scoped secrets
----------------------------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   env
   EnvRef
   s3_secret
   S3Secret
   http_bearer_secret
   HttpBearerSecret
   http_headers_secret
   HttpHeadersSecret

Relational ``user``, ``password`` and Trino ``auth`` accept only ``md.env("NAME")``
references. DuckDB accepts ``secrets=[...]`` containing the scoped variants above.
The former ``*_env`` and flat HTTP credential constructor parameters are removed.
A file or named in-memory DuckDB database with scoped secrets requires
exclusive managed access until its Marivo connection closes.
An explicit ``credential_scope`` takes precedence over the process resolver
configured by ``MARIVO_CREDENTIAL_RESOLVER=module:factory``. With neither
configured, Marivo checks the environment and then the user-global cache.
The process resolver's zero-argument factory runs on the first credential
request and its instance is shared across threads. A factory load failure stops
the lookup with ``DatasourceCredentialError(reason="unavailable")``. Marivo keeps
host-resolved values in memory. DuckDB connection tests validate a literal
round-trip. Endpoint access requires a separate S3 or HTTP operation.

Inspection & snapshots
----------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   inspect
   SourceInspection
   DiscoveryEvidence
   PartitionInspection
   raw_sql

``snapshot.show()`` displays captured facts without a source query
for a ``DiscoveryEvidence``, including its selected columns, retained-row shape, and value
evidence state. When ``persist_values=True``, ``snapshot.retained_values`` is a
tuple of dictionaries keyed by the selected column names; with the default
``persist_values=False`` it remains unavailable and no follow-up query occurs.

Scope helpers
-------------

Datasource specs and explicit scopes expose bounded ``render()`` / ``show()``
cards for agent-relevant state. Specs show only their core connection target,
credential field names, declared wall-clock timezone, and hidden-configuration count; scopes show guards and
a bounded predicate preview. Read ``.fields`` / ``.env_refs`` or ``.values``
for exact data. Use focused type Help for available operations.

.. autosummary::
   :toctree: api/
   :nosignatures:

   partition
   time_range
   unpruned

``time_range`` requires two endpoints with matching kind and awareness. Inspection
requires aware datetime bounds for aware timestamps (including native MySQL
TIMESTAMP and ClickHouse DateTime), naive datetime or date bounds for naive
timestamps, and date bounds for DATE. Mismatches fail before acquisition with
``query_executed=False``. Aware bounds retain UTC evidence encoding; no source
timezone declaration fills boundary awareness.

Description
-----------

``python -m marivo help`` is an environment bootstrap only. Use the sole public
coordinator, ``marivo.help("datasource.<target>")``, for bounded focused help
rendered from the datasource registry. The ``md`` namespace executes datasource
operations and intentionally has no ``md.help()`` alias. A
``SourceInspection`` card points to
``marivo.help("datasource.SourceInspection.sample")`` for the complete
single-process acquisition and query-free projection chain.
For inspected tables, ``inspection.source_column(name)`` returns the physical
field name for use in a projection. Source constructors use ``columns`` only
to select and name fields; source types are read or inferred when execution
first needs them.

Catalog & refs
--------------

Datasource identities use ``marivo.semantic.ref.datasource(...)``. The
datasource module accepts that exact ref at inspection and raw-SQL boundaries,
but does not define a second ref type.

Use ``catalog = md.load(workspace_dir=...)`` to bind a project, then
``catalog.list()``, ``catalog.describe(name)`` and ``catalog.test(name_or_ref)``.
The Catalog retains that workspace when cwd or environment variables change.
Listing and description read declarations without opening a connection;
testing performs a live literal round trip and may cache environment credentials.
Read datasource names with ``[item.name for item in catalog.list()]``.

.. autosummary::
   :toctree: api/
   :nosignatures:

   DatasourceCatalog
   DatasourceList
   DatasourceSummary
   DatasourceDescription

Datasource vs source
--------------------

``md.duckdb(...)`` declares a DuckDB datasource. ``md.table(...)`` is the source
descriptor for internal tables/views inside supported datasources.
``md.parquet(...)`` and ``md.csv(...)`` remain DuckDB file sources.
``md.json(...)`` covers DuckDB JSON files and URLs, including a parameterized
JSON-body POST request. These sources are used with a datasource ref in inspection and
snapshot calls; they are not datasource declarations. Analysis also consumes
HTTP GET/POST sources whose request values are concrete in the Entity's source
definition. Unresolved ``md.source_param(...)`` values remain supported by explicit
sampling and Semantic preview, and reject Analysis before HTTP acquisition.
Analysis reuses each response within one evaluation without automatic pagination.

Metadata & sources
------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   TableSource

Results
-------

``md.raw_sql(...)`` returns a terminal ``RawSqlResult`` containing the full
query result by default. With a positive ``max_rows=N``, PostgreSQL (psycopg),
MySQL or MariaDB (PyMySQL), Trino (direct statement protocol), and ClickHouse
(streaming RowBinary) consume at most N+1 rows. The result retains at most N,
and ``truncated`` is true only when row N+1 was observed. DuckDB rejects a
requested bound before submission. Both paths pass the original SQL to the driver.
Bounded results require distinct output column labels. For bounded ClickHouse
reads, omit ``FORMAT`` and cast unsupported types to ``String``. The reader
preserves all ``FixedString`` bytes and returns timestamps in UTC.
``returned_row_count`` equals ``shape[0]`` and ``len(rows)``. For a truncated
result, the total query row count is unknown. A result-row budget leaves source
scan cost and memory per row dependent on the query. Ordered ``columns`` and
isolated ``to_pandas()`` are
available, but ``RawSqlResult`` has no ``contract()``, typed affordances, or
typed-analysis re-entry.

``RawSqlResult.show(n=None, max_output_bytes=8192)`` displays all returned rows
that fit the UTF-8 budget, including the printed newline. ``n=0`` shows only
metadata and columns; ``max_output_bytes=None`` removes the display budget,
not the query result. ``render()`` accepts the same controls and returns text
without a newline. Display omissions do not truncate the retained result.
Business coverage remains unknown: Raw SQL does not establish semantic coverage.

.. autosummary::
   :toctree: api/
   :nosignatures:

   DatasourceTestResult

Inspection records and acquisition scopes
-----------------------------------------

Read physical extents, partitioning and execution capabilities from returned
``SourceInspection`` / ``PartitionInspection`` fields, and connection failure
causes from ``DatasourceTestResult.failure``. Their concrete type and field Help
remain available through ``marivo.help(type(value))``. Construct scopes with
``partition``, ``time_range`` or ``unpruned``; their record classes are not root
module exports. Source descriptors likewise come from ``table``, ``csv``,
``parquet``, ``json`` and ``source_param`` rather than direct IR construction.

Declaration imports
-------------------

Each declaration read uses fresh namespaces and supports relative imports such as
``from .settings import WAREHOUSE_PATH`` without changing ``sys.path``. Model
absolute imports are unsupported; installed dependencies use ordinary imports.
Modules remain until process exit. A DatasourceCatalog retains its workspace and
reads current declarations on each operation; it does not freeze a semantic snapshot.
