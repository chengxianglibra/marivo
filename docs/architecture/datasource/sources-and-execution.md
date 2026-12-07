# Physical Sources and Execution

Physical descriptors identify data within a [datasource](README.md). They do not
assert Entity identity, business units, allocation or Metric semantics.

## Physical sources

A source descriptor names *what to read* inside a datasource. It is not a
datasource declaration; it is paired with a `DatasourceSymbol` in inspection,
discovery, and `ms.entity(source=...)`.

| Constructor | IR | Meaning |
|---|---|---|
| `md.table(name, database=..., columns=...)` | `TableSourceIR` | A catalog-backed table/view with an optional output-name to physical-column projection (any SQL backend). |
| `md.parquet(path, hive_partitioning=...)` | `ParquetSourceIR` | A self-describing DuckDB file source over Parquet. |
| `md.csv(path, columns=..., header=..., delimiter=...)` | `CsvSourceIR` | A DuckDB CSV file source with inferred types and an optional output-name to header projection. |
| `md.json(path, columns=..., format=..., records_path=..., query_params=..., method=..., body=...)` | `JsonSourceIR` | A DuckDB JSON source with inferred types, optional JSON-path projection, and runtime-bindable query-string or POST-body values. |

`TableSource` is the public union of these four IRs. File sources
(`parquet`/`csv`/`json`) are read by the DuckDB engine, so they attach to a
DuckDB datasource ref; `md.table(...)` works against any backend. Parquet carries
self-described physical types. Table, CSV, and JSON sources do not accept authored
physical types: the source is the authority for those facts. The `columns=`
argument is an optional projection mapping stable output aliases to physical
column names or JSON paths. Omitting it exposes all discoverable columns. Source
construction, `ms.entity`, `ms.load()`, and `frame.show()` remain source-I/O
free. Database metadata is read only when execution needs types, and only for the
required dependency closure. CSV and JSON types are inferred during their actual
read; remote JSON is not fetched only to inspect its schema.

Construct source descriptors through these helpers and `md.source_param(...)`.
Concrete source record types retain type and field Help, but are not root-module
constructor exports. Inspection metadata records are acquired through
`inspection.physical_extent`, `inspection.partitioning`,
`inspection.execution_capabilities` and `inspection.partitions().partitioning`.
Connectivity failures are read through `md.load().test(...).failure`. Their fields and
concrete value types remain part of the returned-data contract; use
`marivo.help(type(value))` for the owning type and member routes.

### Source projections and observed types

Supplying `columns=` to `md.table(...)` selects and renames physical columns. Its
type is `Mapping[str, str]`: output name to physical column name. It does not
declare types or accept column descriptor objects. Physical identifiers are quoted atomically, so
dots, spaces, reserved words, and punctuation are treated as one identifier:

```python
events_source = md.table(
    "raw.events",
    database="warehouse",
    columns={
        "event_time": "event.timestamp",
        "score": "_generated_score",
    },
)
```
The mapping is a complete allowlist when present. Execution resolves the selected
physical columns and their actual types from the backend; undeclared physical
columns do not constrain the source contract. `md.inspect` reports available
physical metadata and a copyable projection. Metadata that is unavailable remains
unknown; it is not filled from a user assertion. Unsupported necessary types fail
when the execution closure consumes them. Unused columns do not add execution
type restrictions.

PostgreSQL, MySQL (including MariaDB), and Trino fixed-width CHAR/CHARACTER columns
retain their observed physical type and width in inspection. Backend type mappers
admit them as logical strings for Entity and Dimension validation, including
expression Entity inputs and declared keys. This mapping adds no SQL cast,
trimming, padding or collation emulation: source comparison, grouping and returned
values follow the backend and reader. CHAR is not a numeric Measure type.

Governed `SourceSession` reads, including `collect_bounded`, run through the
selected Ibis backend and return a pandas DataFrame. Value conversion follows
Ibis/provider behavior and may be
lossy; for example, a provider may turn an invalid date into a null value.
DuckDB `SourceSession` reads and qualified typed PostgreSQL and Trino Analysis
reads consume Arrow results before pandas inference. The provider mapper uses
pandas Arrow extension dtypes for integers and floating-point values.
Integer values that fit the native Arrow result type remain exact alongside
nulls without a float64 intermediate. Noninteger values retain native Ibis Arrow
type, representability and precision limits; their pandas representations need
not match the backend's `execute()` results. Ordinary PostgreSQL authoring, basic
reads and bounded inspection (`collect_bounded`) retain native Ibis pandas
conversion, including JSON object/array values and its existing precision and
representation limits. MySQL preserves exact numeric cursor values through its
private PyMySQL adapter before pandas inference, as described below. Other
backends retain their existing native execution paths.
Marivo does not add a per-value Arrow round-trip audit. Source schema and
projection admission, requested row/time bounds, and downstream key, nullable-value,
time, and persistence-schema checks remain in force.

Analysis binds numeric output types before execution and writes required Decimal
result casts into Ibis expressions; the existing pandas/stage boundary consumes
their actual native results. Business-required
conversions and complete key, null, unit and time checks remain explicit.
Datasource access alone grants no operation-specific Analysis qualification.

Missing selected optional drivers raise `DatasourceConnectionError` with the
backend-specific `marivo[backend]` installation repair. Unselected drivers are
not imported by provider discovery.

Native Analysis reads containing a declared ClickHouse Distributed input use a statement-owned
Ibis compiler for GLOBAL IN/JOIN. Subquery inputs are evaluated completely on the
initiator and broadcast to shards, including when keys or groups span shards.
The compiler preserves declared source tables, View predicates, parameters and
native aggregate semantics; it does not change distributed_product_mode. Local
MergeTree compilation continues through the ordinary instance compiler.

Native temporal analysis admits PostgreSQL `timestamptz`, MySQL `TIMESTAMP`, and
ClickHouse `DateTime`/`DateTime64` through microseconds as physical instants.
Naive timestamp and business-date interpretation comes from the time dimension's
parser declaration, then its Datasource `wall_clock_timezone`; an `hour_prefix`
inherits its prefix dimension's effective declaration. Missing source declarations
are rejected before business reads. IANA names and fixed offsets share one
normalizer; fixed offsets lower through offset arithmetic rather than backend
zone-name parameters. Source and report timezones have separate owners.

DuckDB, PostgreSQL, MySQL and Trino retain private UTC connection settings for
transport and internal carriers. ClickHouse does not gain a session-timezone
setting. No reader or host timezone probe establishes source meaning, and an
aware physical type ignores the datasource's wall-clock default. Ibis/provider
conversion owns representation of returned values; Marivo does not require
lossless round-tripping through a custom source decoder. Backend conversion owns
DST gap/fold behavior.


For ClickHouse tables, inspection also reads active `system.parts_columns` and
exposes safe adapter-only physical columns through
`SourceInspection.projectable_columns`. Each row carries the exact physical
name accepted by `columns=`, its observed backend type, and nullability.
Columns with conflicting part types or unparseable backend types are warned
about and omitted. This is physical-column discovery, not Map key enumeration:
dynamic keys that have not been materialized remain outside the governed source
contract and require upstream materialization or a governed database view for
typed Analysis. `md.raw_sql(...)` can answer a separate terminal question about
such data, but its result cannot become a governed source binding.

For a wrapped response, `records_path=` selects the array whose records are read.
Additional object fields are ignored when a projection is supplied. Types are
inferred from returned values. HTTP JSON fields missing from every record or
null in every record retain Arrow's `null` type in the bound relation; they are
not assigned a guessed scalar type. Declaring such a column does not block
Analysis, field preview, or datasource sampling that does not use it. Consuming
operations enforce their normal input-type contracts: an untyped Measure still
fails, while an explicit cast or null predicate can produce a typed expression.
Local JSON continues to use DuckDB's native type inference, which can differ
from HTTP Arrow inference. The record path is intentionally limited to `$` plus object-member
access, such as `$.data` or `$.result.items`; filters, wildcards, recursive
descent, and array indexing are not supported. An empty records array cannot
establish declared column types and fails when those types cannot be inferred.
A missing path or a non-array value fails at execution.

For JSON, each `columns=` value is a relative JSON path: `a.b` selects a nested
object member, `a[0].b` selects a fixed array index, and `a[].b` traverses an
array. Traversed sibling fields must share one array prefix and are projected
from the same element, so their values remain correlated. Independent traversal
roots and more than one traversal in a path fail at declaration instead of
creating a Cartesian product. A record whose traversed array is missing, empty,
or null produces no rows. Top-level field names may contain punctuation or spaces.

```python
changes = md.json(
    "http://change-focus.example/api/v2/change/list",
    columns={
        "change_id": "change_id",
        "app_id": "specificsource[].appid",
        "app_name": "specificsource[].name",
    },
    records_path="$.data.change_infos",
)
```
Parameterized API URLs keep their stable request shape in the semantic project.
For explicit datasource sampling or Semantic preview, placeholders accept
request-specific values supplied to that authoring read:

```python
samples = md.json(
    "http://hawkeye.example/report/api/v2/query_range/datasource/81",
    columns={"metric": "metric", "value": "value", "values": "values"},
    records_path="$.data.result",
    query_params={
        "query": 'sum(pending_containers{q1=~"llst_queue|sycpb|report"}) by (cluster, q1)',
        "start": md.source_param("start"),
        "end": md.source_param("end"),
        "step": "60s",
    },
)
```
`query_params` values are scalars or flat, non-empty scalar lists. Lists encode
as repeated query keys. `md.source_param(name)` declares a required, non-secret
runtime value and may resolve to either shape while occupying one complete query
parameter value; it may also appear inside a fixed list. Marivo URL-encodes names
and values and does not interpret substring templates. The URL may already
contain unrelated fixed parameters, but declaring the same name in both the URL
and `query_params` fails closed.

A JSON-object body enables the minimal POST API case. Definition loading and
metadata inspection do not send the request. An actual read acquires and parses
the response before binding its inferred DuckDB relation; Analysis does this
during evaluation preparation. `POST` requires an HTTP(S) URL and `format="auto"`.
`md.source_param(...)` may occupy a complete value anywhere in the body,
including inside an object or array, and may resolve to a scalar or flat,
non-empty scalar list. It does not interpolate string fragments.

```python
gpu_servers = md.json(
    "https://root.example/api/v1/graphql",
    columns={
        "name": "name",
        "bs": "bs",
        "gpuAbstract": "gpuAbstract",
        "status": "status",
    },
    method="POST",
    body={"query": "{ queryServers { name bs gpuAbstract status } }"},
    records_path="$.data.queryServers",
    query_params={"policy-domain": "gpus"},
)
```
Authentication headers are resolved from the owning DuckDB datasource and are
sent only when the final URL is inside its declared HTTP secret `scope`. The body shape
stays in `md.json(...)`; explicit reads supply declared non-secret parameter
values without changing that declaration.

For example, one change-focus page can declare its app and page number as
request-scoped values without turning pagination into datasource behavior:

```python
changes = md.json(
    "http://change-focus.example/api/v2/change/list",
    columns={"change_id": "change_id", "title": "title"},
    method="POST",
    body={
        "platform_id": 1,
        "source_type": 2,
        "specific_source": [md.source_param("app_id")],
        "env_id": [1],
        "page_num": md.source_param("page_num"),
        "page_size": 100,
    },
    records_path="$.data.change_infos",
)
```
Marivo executes one request for one binding. Automatic page traversal, app-list
fanout, watermarks, and ingestion remain outside this physical-source contract.

Explicit datasource discovery supplies parameters to the bounded read:

```python
inspection = md.inspect(warehouse, samples)
snapshot = inspection.sample(
    scope=md.unpruned(max_rows=1000, timeout_seconds=30),
    columns=("metric", "value", "values"),
    source_params={"start": "now-3600", "end": "now"},
)
snapshot.show()
```
`source_params` must provide exactly the declared parameter names. Each value is
a scalar or flat, non-empty scalar list; the normalized binding enters evidence
identity. Discovery evidence is bounded physical evidence, not a typed
Analysis input.

Datasource sampling and Semantic preview accept explicit JSON parameter bindings.
Analysis admits local unparameterized GET JSON and complete HTTP(S) GET/POST
JSON sources on DuckDB. Declare concrete non-secret request values directly in
`md.json(query_params=..., body=...)`; the Entity, its fields and Metrics retain
that physical definition. `compute()` and `persist()` take no source parameters.
Every pending source dependency is checked before any HTTP request; unresolved
`md.source_param(...)` names fail with the owning Entity and a repair directing
the author to complete its source definition.

During one evaluation, HTTP JSON acquisition reuses the parsed response for the
same datasource configuration, final URL, method, body, headers and format.
Different projections may consume the same response. Schema inference, checks
and multiple source Frames do not refetch it. Preparation can therefore have
read API business rows before a later type or operation qualification fails;
that failure returns no completed result. Owned connections and temporary tables
close before success or failure. Re-evaluating a pending expression fetches again;
completed and reopened Frames consume fixed data. There is no cross-evaluation
response cache, automatic retry or page traversal. A requested page does not
establish completeness of the API collection.

### Ibis-owned analysis reads and terminal raw SQL

Marivo-managed backend instances inherit Ibis relational compilation with narrow
native aggregate corrections. A shared source aggregate policy qualifies accuracy
and actual input types before executing aggregate queries. HTTP JSON acquisition
already reads response rows during source preparation to infer those types.
ClickHouse exact distinct/quantile
map to `uniqExact`/`quantileExactInclusive`; PostgreSQL/MySQL reject unsupported
approximation, and MySQL/Trino reject exact quantiles. These private compiler
adapters do not mutate upstream global compilers, rewrite compiled SQL text, or
add submission authority. Filtering, joins, grouping and scalar expressions
continue through Ibis; issued and executed SQL use the same instance compiler.
On ClickHouse, identical-to on same-width signed integer operands can compile
to ordinary equality when direct physical fields or literals prove both sides
non-null. The first join's ON clause can use this proof on its direct inputs
before null extension. Expressions over joined fields use the qualified null-safe
comparison.
Trino can bind typed Date, Boolean, signed integer and Decimal key columns in
position-aligned arrays when a key relation would otherwise use per-row UNION.
Qualified key predicates retain priority for direct parameter projections when
their fields can be rebound in the result. Key joins retain their parameter
relation for filtered keys, dependent join predicates or later right-preserving
joins. Semi-joins also retain it when their projection omits a needed key.
For a typed exact semi-join before a right-preserving join, the Trino compiler
can use an inner join against distinct keys to keep membership at its original
position.

Within one source session, identical unparameterized DuckDB expressions can reuse
their compiled syntax tree. The memo belongs to the exact compiler instance,
distinguishes limits and compilation options, and is cleared on session close.
Each rendering receives an independent tree; qualification, schema and ownership
checks still run for every issued read. Parameterized reads retain ordinary
compilation, and execution still uses native Ibis hooks and Arrow conversion.
This memo contains no query results and is not shared between source sessions.

Provider operation support and exact Analysis method qualification are separate.
The selected engine provider registry is lazy. `SourceSession` binds table and
view relations on DuckDB, PostgreSQL, MySQL, Trino, and ClickHouse, and DuckDB
CSV, Parquet, local JSON, and HTTP JSON with optional datasource-scoped credentials.
It checks exact source
identity, runtime JSON parameters, relation ancestry, additional physical
inputs, and the bound relation schema before execution. DuckDB reads and qualified
typed PostgreSQL Analysis `query.source_read` v1 reads call the native Ibis
backend's `to_pyarrow()` and convert its result to pandas with the native numeric
dtype mapping above. Trino `query.source_read` v1 reads that need no extra Ibis
preparation submit the SQL already issued by that SourceSession. Trino retains
the native cursor, Arrow batch conversion and pandas mapping used by Ibis.
Other Trino reads use the Ibis Arrow route. Both providers select the transport
using the actual `PhysicalRequirement` from the issued-read proof. MySQL uses a private PyMySQL
adapter with the Ibis MySQL compiler. Its issued reads consume the original
cursor values before pandas inference, apply MySQL temporal conversion, and
reconstruct integer, Decimal, floating and boolean columns from those values.
This preserves nullable integers and Decimal values without a float64
intermediate, and distinguishes SQL NULL from floating NaN. There is one owned
connection and one business SQL submission; no driver fallback or upload of
in-memory tables is provided. Ordinary PostgreSQL authoring, basic and
`collect_bounded` reads use native Ibis pandas conversion. Ibis and each provider
own native value conversion. Column
order, source binding, requested row/time bounds, and downstream key, nullable-value,
time, and persisted-schema checks remain governed. A completed DataFrame read
does not prove server-side query termination after an interruption or timeout.
A Frame evaluation reuses one backend per datasource within each project and
credential scope. Qualified pending inputs to a Trino or ClickHouse comparison
can share their SourceSession's physical bindings and catalog facts. Each input
prepares and completes its own logical reads and checks. Preview, sampling,
connectivity probes and terminal SQL own their
connection scopes. The backend lease closes after its final consumer. Ibis
and native drivers manage the transactions required by their operations. Close confirms release only after Ibis disconnect succeeds. A failed
close, or a backend without disconnect, leaves the lease unreleased so a later
close attempts disconnect again; a confirmed release is not disconnected twice.
Borrowed source sessions leave disconnection to the connection owner. Cleanup
continues across resource failures and records disconnection only after
confirmed release; it does not actively cancel remote queries.

Trino table binding fetches column ordinals with raw types and nullability. The
SourceSession uses one catalog response for schema construction and physical
`VARCHAR` facts. It resolves an omitted schema on demand and caches it only for
the active source binding scope. Qualified direct `VARCHAR` keys can use native
equality and grouping for returned-key semantics. `CHAR` and unproven expressions
use the existing byte-key representation. ClickHouse shares scoped `system.tables`
and `system.columns` facts among topology, string decoding and stored-projection
admission. The database name and its single-element tuple form identify the
same ClickHouse database. A stored projection requires a supported engine and
visible ordinary columns with empty `default_kind`. Missing column metadata
disables optional string fusion. Required topology checks still apply.

`SourceSession.execute` resubmits the same issued read at most twice when its
engine profile classifies the raw native failure as transient, waiting a jittered
1s and then 4s upper bound. ClickHouse classifies structured server codes
202, 203, 210 and 279, gateway HTTP 429/502/503 without a ClickHouse exception, and connection
attempts that never reached the server. Timeouts (including gateway 504), memory
limits, read failures after submission and all other errors propagate unchanged.
Managed ClickHouse connections default `query_retries` to 0. Explicitly setting
`extra={"query_retries": 2}` enables driver status retries within each Marivo
attempt, including retries for HTTP 504. The two-resubmission limit counts
Marivo attempts only. The driver also handles low-level connection recovery.
Native errors without a recognized code, HTTP status or connection cause
propagate without a Marivo retry. Other providers classify nothing as transient.
Resubmission keeps the SQL, route, connection and submission record; each wait
is logged as `query.retry` within the original query's correlation id.

The Analysis handoff explicitly declares join and union in addition
to scan, filter, project, group and count. The basic physical requirement
admits join/union only on DuckDB; other providers retain their existing operation
set. This physical allowance does not grant method semantics or cross-datasource
federation. Exact method/type/table-form qualification and all bound key, nullable-value
and pairing checks remain owned by Analysis. Expressions still pass unchanged
through the same relation-ancestry, schema and submission checks.

`md.inspect` resolves a table through that owner before provider metadata
inspection. `SourceInspection.sample`, snapshots, Semantic preview, and
online validation business checks use bounded source-bound session reads. They
remain distinct evidence: metadata describes observed structure, a sample
describes only selected bounded rows, `catalog.test` and online validation connectivity
prove one compiled literal round trip, and explicit online validation checks report
only their requested business scope. Optional metadata failures may yield
schema-only or unavailable observations; a fact required for admission cannot
be inferred from a sample or silently supplied. Five backend metadata profiles
read the bound Ibis relation schema as the authoritative column baseline and
obtain optional catalog facts — comments, column nullability and ordinals,
view kind and definitions, primary keys and unique constraints where the
provider exposes them, partition topology, physical estimates, and ClickHouse
projectable columns — through the provider statement channel: a closed
registry of provider-owned fixed statements (statement text is pinned by snapshot tests and submissions are audited on the
backend). Every registered metadata statement has exactly the
owning `datasource.metadata.<backend>` purpose; scoped S3 and HTTP credential statements
have only `datasource.credentials`. Empty purpose sets grant no submission
authority. Parameterized statements may render quoted identifier slots but never
literal slots; bound credential values stay out of submission logs. Cross-provider and cross-purpose requests reject before native SQL.
Each fact query that fails yields that fact's
unavailable warning while inspection still succeeds; a total failure yields
schema-only. MySQL invocation-local bulk key requests additionally read the
active session's `max_allowed_packet` through this fixed metadata channel.
ClickHouse compiled reads check `max_query_size` using the client's effective
override or its existing server-settings cache, including the native result-format
suffix in the UTF-8 byte count. This adds no metadata query. Unknown capacity
retains native enforcement; a zero value disables only this parser-size limit.
Their JSON storage and final compiled SQL bytes are checked against that
capacity before the target business read; SQL is encoded with the native
connection's encoding. This does not change the server setting, split completed
aggregates, or replace Ibis execution. Unknown view kind is `None`, not `False`. DuckDB catalog facts
are qualified by database, schema, and table. Composite unique constraints
retain their constraint identity and column order. A consumer requiring one
of those facts rejects the affected cell. Trino uses `SHOW COLUMNS` to bind
`$partitions` relations because the column catalog can omit them. Trino
`$partitions` and ClickHouse `system.tables` / `system.parts` partition-value
reads use bound Ibis expressions. Authenticated DuckDB HTTP sources install a scoped temporary
secret at connection time and send credentials only inside the declared
HTTP secret `scope`; see [connection credentials](README.md#credentials-and-secret-persistence) for the declaration contract.

MySQL isolated authoring readers install and read back the native session
`max_execution_time` through two provider-owned statements. Their purpose is
`datasource.native_query_timeout` and the positive integer setting fits the
server's millisecond range. Ordinary preview, sample and raw SQL
share that configuration. When MySQL's variable is unavailable, `VERSION()`
identifies MariaDB and the reader installs and verifies `max_statement_time`
in seconds instead. A server that exposes neither variable fails before the
business read, as do denied and mismatched configuration. A confirmed setting
for the same timeout is reused on that reader. The setting
covers only eligible read-only SELECT statements. Marivo does not create a
control connection, send KILL, duplicate/shut down sockets or run a timer.

ClickHouse readers use native query settings with throwing overflow so timed-out
partial data cannot become a successful typed result. Marivo neither requires
query-cancellation permissions on system.processes nor creates a control client.
Errors retain diagnostics and actual submission facts. Cleanup releases owned
source connections; connection closure alone never proves remote query
termination. Failed reads retain their ordinary operation error boundary.

`md.raw_sql(datasource: DatasourceSymbol | Datasource, sql: str, *, reason: str,
timeout_seconds: int = 600, include_types: bool = True, max_rows: int | None = None,
project_root: Path | None = None) -> RawSqlResult` remains Marivo's managed
terminal SQL escape hatch for questions outside its governed Analysis capability.
`md.raw_sql` is the sole public raw SQL terminal entry.
Marivo passes the original SQL text to the driver with a required nonempty reason
and a positive native timeout request (600 seconds by default). Unsupported query timeouts are skipped.
Connection acquisition retains separate native 30-second settings. Explicit
`timeout_seconds` values override the query default; Trino receives this value
as its `query_max_run_time` session property. The input is not parsed to classify
SQL as a diagnostic. Each call uses a dedicated connection and applies its
declared settings and native permissions. Use read-only SQL and source-reader
credentials. With write-capable credentials, submitted SQL can change the
source even if fetching the result fails.
Native timeout setup, statement and fetch failures report a
`DatasourceRawSqlError` with a structured `code`, the observed execution state
and a bounded, redacted backend diagnostic. Recognized Trino statement errors
point to SQL, object names, permissions or time limits. Explicit connection
failures point to the datasource test. Unrecognized failures use `unknown` and
ask the caller to inspect the native diagnostic. A failure after submission can
still leave source changes.

In Trino, qualify names with catalog and schema when there is no default schema.
Quote each identifier separately as needed, for example
`"catalog"."schema"."table$partitions"`. Use `SHOW COLUMNS FROM catalog.schema.table`
to discover columns on the intended table or metadata relation.

The unbounded path retains the full result with its columns, types and execution
context. Pass a positive `max_rows=N` to read at most N+1 result rows and retain
the first N. The extra row is the sole witness for `RawSqlResult.truncated`.
Results with zero or exactly N rows retain their schema and have `truncated=False`.
When truncated, the query's total number of rows remains unknown.
Give bounded result columns distinct aliases. Duplicate labels produce a
structured result error after submission. Text that the selected connection
cannot encode fails before submission. Successful raw SQL completion records
count consumed result rows, including the probe when a result is truncated.
Failed query completions leave `consumed_rows` at zero. The failure state and
diagnostic identify that outcome even when the driver had received some rows.

| Datasource and driver | Bounded retrieval |
| --- | --- |
| PostgreSQL with psycopg | Libpq single-row mode. PostgreSQL receives the original query text through the extended protocol. |
| MySQL and MariaDB with PyMySQL | Unbuffered `SSCursor`. The dedicated connection closes without draining unread rows. |
| Trino | Incremental decoding of rows in direct statement protocol pages. The reader stops decoding rows after the probe and does not request another page. It cancels unfinished queries through their continuation URI. |
| ClickHouse with ClickHouse Connect | Streams `RowBinaryWithNamesAndTypes` over HTTP. The header preserves empty result schemas. The reader stops decoding after the probe and closes the response without draining it. |
| DuckDB | `DatasourceSourceCapabilityError` before connecting for `max_rows`. |

For bounded ClickHouse reads, omit the SQL `FORMAT` clause and let ClickHouse
Connect 0.8.17 or later select the result format through the HTTP headers.
Marivo passes the SQL text to ClickHouse Connect, which removes trailing
statement terminators before submitting it.
The reader supports numeric values, dates, timestamps, strings, enums, UUIDs,
IP addresses and arrays, tuples and maps of supported values. It returns
timestamps as UTC instants and retains the native column type names.
`FixedString(N)` retains all N bytes, including trailing zeros. Sub-microsecond
timestamps must fit the pandas nanosecond range. Cast unsupported values or
provider-specific types to `String` in the original SQL.
Before ClickHouse 25.11, the client requests server-side buffering with
`wait_end_of_query=1` to surface errors before decoding binary rows. Newer
servers can report errors inside the stream. The reader checks for tagged
errors in the chunks it consumes and does not drain the remaining response.

The row budget constrains client result consumption. Source scan rows and
bytes, server execution buffers, transport bytes and memory used per retained
value depend on the query and driver. Use predicates, partition filters,
aggregation and SQL `LIMIT` to control work at the source. Closing the local
connection does not confirm remote cancellation. `RawSqlResult` is terminal:
its rows or isolated `to_pandas()` copy confer no Semantic identity, Metric
components, coverage, Artifact receipt or Analysis continuation. It cannot be
passed to `session.members`, `observe`, or a typed source binding.
Raw-SQL result `show()` and `render()` use `n=None, max_output_bytes=8192`.
They fit complete returned rows and report display omissions independently of
query size; unlimited display never fetches more source rows. See the
[business data display contract](../agent-friendly-public-surface.md#data-display-contracts).

The `datasource.raw_sql` Help target and public export remain discoverable.

No other public source, inspection or Semantic expression argument accepts SQL
text, including `backend.sql(handwritten)` disguised as a table. Typed table
bindings still reject predicates, joins, casts and fragments. Governed business
reads, completeness checks, counts and type/time validation are constructed as
Ibis expressions and executed through the selected Ibis backend. The execution
record retains the compiled SQL, expression identity, purpose and submission
outcome. The user-authored text submitted by
`md.raw_sql` is the explicit terminal exception, not an implementation route
for Analysis or a way to satisfy an unqualified method/backend cell. Driver settings use connection APIs. Required timezone or complete-result facts block the affected execution cell. A required governed operation
without an Ibis or registered prepare-then-Python route is blocked. Local Store
SQLite transactions have separate internal persistence authority. SQLite is not
a supported datasource; the local Store remains independent.

### Public connection boundary

Connection creation and backend objects remain private to the datasource adapter. A caller checks
connectivity with `catalog.test`, inspects
physical facts with `md.inspect`, uses bound Ibis reads only through governed
operations, and submits custom SQL only through terminal `md.raw_sql`.
CLI doctor uses its bounded datasource test
path; no public
connection object provides the same bypass.

## Execution logging side effects

Actual governed reads, connectivity probes, registered provider statements and
`md.raw_sql()` write always-on diagnostics to project-local `.marivo/logs/`.
Submission records contain verbatim compiled SQL; completion records describe
the execution outcome and the operation's `consumed_rows` count. Parameterized credential statements
record their fixed template only and never record bound values or sensitive
failure messages. Logging is independent of the usage telemetry switch and
cannot change query results, typed failure propagation or connection cleanup.
See [Session and Runtime](../analysis/session-state-and-runtime.md) for correlation and rolling.
`marivo doctor` without `--connect` remains read-only and produces no execution
logs; explicitly requested connection probes log their SQL without caching secrets.


## Implementation map

Physical descriptors live in [source.py](../../../marivo/datasource/source.py),
with binding in [table_source.py](../../../marivo/datasource/runtime/table_source.py)
and [json_source.py](../../../marivo/datasource/runtime/json_source.py).
[connections.py](../../../marivo/datasource/runtime/connections.py) and
[session_factory.py](../../../marivo/datasource/runtime/session_factory.py) own
connection and session lifetime. [adapters.py](../../../marivo/datasource/runtime/adapters.py)
owns physical bindings, issued reads and submission receipts.

Each engine profile selects its [SQL dialect and query policy](../../../marivo/datasource/engines/query.py).
The dialect owns native expressions and carrier rules. The query policy admits
source routes such as key and sample fusion and selects the complete-key transport.
Analysis and Semantic consume source IR, errors and credential inputs through [datasource.spi](../../../marivo/datasource/spi.py), and governed reads, engines, inspection and stores through [datasource.runtime_spi](../../../marivo/datasource/runtime_spi.py).

### Typed analysis numeric results

Typed analysis retains this reader and supplies explicit Ibis result casts for
bound Decimal arithmetic, Decimal mean and SUM. Integer SUM uses native Ibis
accumulation with an int64 declared output, without an input-widening cast;
Decimal SUM fixes Decimal(38,input_scale). The native Ibis transport conversion
may reject a backend result outside the declared carrier.
Ordinary source integer/Decimal overflow follows the actual provider, including
ClickHouse silent wrapping and native exceptions. A wrapped value that fits the
output carrier can be committed and influence later formulas/selection; safe
conversion does not reconstruct its mathematical value. No independent widened
verification or check-only SUM runs. Unevaluated source arithmetic may not fail.
Explicit finite/null/zero/domain checks and exact identity/count/time/Duration
contracts retain their scope. See [numeric carriers](../analysis/operators-and-frames.md).
