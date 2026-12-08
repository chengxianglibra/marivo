# Session State and Runtime

Session owns exact project execution/persistence context. Evaluation produces
complete data; publication commits that existing result. The
[Frame contract](analysis-frame.md) owns structure and
[Result and method facts](result-and-method-facts.md) owns source-read metadata and method explanations.

## Session and invocation ownership

Session binds project Store identity, frozen timezone, Catalog/source construction
and invocation-local services. Each Session serializes its own first semantic
initialization, publishing the Catalog and source owner only after both are ready.
Failure leaves initialization retryable. Different Sessions may load concurrently
and retain independent snapshots; an explicit project reload never updates an
already initialized Session. This initialization guarantee does not establish
thread safety for arbitrary Session operations. Frames retain exact local ownership without
capturing the producer Session/Catalog, source connection or bound callback.
Frame/Column/FrameAxis dependencies stay alive while consumers need them; no
Session result cache, automatic eviction/spill or public close/unpersist is added.
Pure memory reading/computation does not require the persistent destination writable.

Session methods introduce Catalog, Store, execution ownership or frozen default
timezone. Even source-free `session.values(...)` needs the receiving Frame's
execution and persistence owner. Explicit descriptions introduce no Session;
composition such as
`mv.product(P, Q)` inherits its unique input owner and rejects conflicts.
Receiver methods derive from existing context; public result types are acquired
values, not supported constructors.

Construction, repr, Help and show do not evaluate or create a Run. Compute
completes immutable memory data without Run/Artifact/temporary saved output.
Expression persist is compute followed by publish-existing. Evaluation fails
before Run admission, returns no partial result, and cleans its own resources.
A publishing Run identifies the completed result ID, not a source graph. Result
evaluation may precede admission; commit time belongs to the publishing Run.
Memory persist never rereads sources. Unkeyed stored persist checks commit metadata
and returns the original Frame. Reusing a pending source expression can
read changed data; use the returned fixed root when exact prior values matter.
Pending to_pandas evaluates through compute once per call and then exports an
isolated DataFrame. It creates no Run, Artifact, result files or hidden cache and
does not mutate the expression. Validate export options and names before evaluation.
Completed memory and stored exports retain their existing fixed-data read paths.

Choose retention before execution according to the caller's Python process lifetime.
Keep the returned memory Frame in a persistent process, or complete one-shot work
in the same script without publication. If a later process needs the same values,
persist and output/save the Session and Artifact IDs before the producer exits.
Printing a memory card after computation cannot recover that data once the process
has exited. Session acquisition alone does not recover unsaved results. An existing
exact saved reference needs no new publication; explicit new source evaluation
remains the way to obtain fresh values.

The [analysis skill](../../../marivo/skills/marivo-analysis/SKILL.md) groups
compatible work around the next decision and hands off checked results at the
host's delivery milestones. Independent continuations can reuse the same fixed
input when its scope, grain, coverage and freshness fit. This uses the same
explicit retention and recovery contract.

A source capture resolves named semantic leaves in the Session's completed Catalog
scope after project and owner checks. Same-project objects from another Catalog
may be used by exact kind/path without an original-version lock. Anonymous
operations remain fixed, and later loads do not rebind pending Frames. Attribute
binds new classifications separately in each retained target source scope while
preserving the original Metric graph. Reopen attaches the committed descriptors.
Explicit attribute binds supported saved observations using the pinned Catalog.

## Explicit lifecycle and frozen context

Use `mv.session.get_or_create(name, *, question=None, timezone=None, domains=None)` to
create a new project-unique name or recover the exact existing name. Empty names
and surrounding whitespace fail. Creation freezes question, normalized domains
and timezone. `timezone=None` resolves the system zone once at creation, retaining
its normalized identity, kind and `system` origin; `domains=None` selects all
authoring domain directories. Explicit IANA names and UTC offsets use the shared
timezone normalization rules and save origin `explicit`. An invalid explicit zone
fails. `session.timezone` returns the saved normalized name and
`session.timezone_origin` returns `explicit` or `system`; repr and `.show()` expose
both facts.

System resolution accepts a loadable IANA name from `TZ`, optionally preceded by
one colon. Empty `TZ`, explicit offset spellings, POSIX rule strings and paths
raise `ReportTimezoneUnresolved`, with repair to pass `timezone="..."`. With no
`TZ`, a POSIX `/etc/localtime` symlink into zoneinfo supplies its name and a
missing localtime file means UTC. A regular file, broken or unrecognized symlink,
or Windows without `TZ` requires an explicit timezone. Resolution never guesses
from file contents, libc or the current clock offset.

On recovery, omitted or `None` configuration retains saved values without
rechecking the system timezone. Non-None question, timezone and domains must
match the saved description, normalized timezone identity and sorted, deduplicated
domain scope. UTC aliases and zero offsets match saved UTC; other IANA links
retain their own identities. Conflicts raise `SessionStateError` before recovery, with expected
and received values and the existing ID in `error.repair.candidates`; callers
can omit the configuration, pass matching values or use a new Session name.
Acquisition never rewrites the saved configuration or sets a current Session.
Concurrent creators share the unique-name transaction; a losing creator follows
the same configuration checks and recovery path. An active writer still rejects
recovery. `get_or_create` is the sole name-based acquisition entry point.

A Session pins one semantic version. A Catalog load runs a strict load of the saved
domains and, when authored files were executed, requires that version to be
registered and records its ID in the `sessions` row once. A load with no authored
files leaves the Session unpinned. `session.semantic_version` reads the record
without loading a Catalog and is None before a version is pinned. Every later
Catalog load of a pinned Session, including after
`resume` or a name-based `get_or_create`, calls `ms.load(version=<pinned>)` and
never reads workspace files, so later semantic edits take effect only in a new
Session. A missing or damaged version fails that Catalog load with its structured
repair and does not fall back to the workspace; `persisted_frame` and its reads
do not need the Catalog and keep working. Session summaries, inspection, Frame
show and fixed-result HTTP reads report the pinned version.

`mv.session.resume(session_id)` opens only that exact existing identity and performs
necessary recovery under the writer guard. `recent()` is bounded read-only
name/ID discovery; `inspect(session_id)` is exact-ID read-only inspection, returning
a SessionSummary with saved timezone/origin, basic metadata and Artifact count. Neither discovery nor
inspection performs recovery. There is no implicit current Session or activation. A resume with no recovery work, an inspect,
or compute does not refresh updated_at; it records committed state changes.

Session recovery checks the original publishing transaction and owned resources
without source recomputation and refuses an active writer. Run records and
identities remain internal; no public Run history or targeted reconciliation is
exposed. `session.members(entity, ...)` selects represented identities from a resolved Entity. Its exact version anchor selects membership for this call. Later field and relationship reads carry their own anchors. `values` defaults
to `by=()`. Source-free typed literal frames and `population_from(..., on=())` need
no unrelated Catalog load. Session has no source_bindings or graph method.

## One prepared stage schedule

Invocation capture collects exact Frame operands and sidecars without opening
sources. Source preparation opens and qualifies only explicit source inputs
under the evaluator's existing context stack. The pure compiler fixes one
topological schedule for source, literal, fixed and local operations. Source
Ibis executes through its declared datasource and returns pandas. Fixed reads
consume complete memory/stored data; local operations reuse existing kernels.
There is one prepared schedule, without recursive compute or a second local SQL executor.

Pending table inputs to `compare` share a Trino or ClickHouse SourceSession when
they have the same evaluation, datasource binding, semantic state, credential
scope and consumption timezone. The source owner retains physical bindings
and metadata for these inputs. Within one evaluation, an exact native calendar
request is reused for the same owner, coordinate and window rules. This includes
requests for a direct shift's origin. Each input still owns its prepared schema,
calendar and logical reads, and its checks complete before the comparison runs.
Local filters and Top operations over an unchanged Frame schema can reuse their
input coordinate checks for the resulting subset of original rows. Publication
and independent reads continue to validate their own coordinate data.

Python hosts can call `mv.required_datasources(frame)` on each output before
materialization. It returns a `frozenset[str]` of declared datasource IDs from
the captured query and Frame-backed Population inputs, including sources needed
to prepare physical schemas. The lookup opens no source connections, resolves
no credentials and reads no result payloads. Fixed inputs and source-free
expressions yield an empty set. An explicit attribution on a saved result can
add fresh dependencies. An unresolved dependency or JSON request parameter
raises `AnalysisError` with a repair. Check authorization for the returned IDs
before running the expression. Saved `source_reads`
continues to describe the reads recorded during execution and inherited by a
fixed result.

DuckDB HTTP JSON sources keep concrete GET/POST parameters in their semantic
source definitions. Before acquisition, preparation checks all pending source
dependencies for unresolved request placeholders. It then acquires each complete
request once per evaluation and infers its schema from that response; API business
rows can already have been read when a later preparation check fails. Shared
requests across source Frames reuse the parsed response, including independent
projections. This response reuse is owned only by the evaluation and preserves
datasource/credential isolation. No automatic pagination or retry occurs.
`compute()` and `persist()` retain their existing signatures. Fixed Frame
operations and reopening never recover a request or read its API again.

After Frame planning, a qualified pending read or observation with one consumer
can bound Top in its native source statement. The planner requires complete
ordinary integer/string keys and a supported score and projection. Direct
Int64 scores, qualified Float64 or exact Decimal scores and certain native
aggregate scores are eligible. Datasource supplies the exact carrier and
ordering checks. Oversized limits and projections whose transport cannot be
proved retain normal source completion.

On Trino and ClickHouse, qualified pending observations over ordinary signed
integer groups can filter a direct count or extremum and bound Top in one
source statement. The filter uses exact integer comparisons and keeps the
complete key order for ties. Inputs with strict reduction checks retain their
original completion and diagnostics.

Demanded full-input numeric, nonnullable and other retained integrity checks
precede cropping, including Top(0). A complete candidate key can discharge the
duplicate-key check. Otherwise the input must complete that check before
cropping. The direct Int64 route also returns a source row-count summary.
ClickHouse string keys finish through the decoder before Frame key operations.
Use explicit source_check to audit source declarations.

Qualified pending fix, reduce, partition statistics and same-source alignment can
also finish within one source statement. Their admission checks the bound
physical relation, key and value carriers, source owner, consumers, and required
checks. A provider without exact full outer alignment completes that step locally.
Completed and reopened inputs use their captured data without source reads or
uploads. Other inputs follow their original stage boundaries.
[Top and terminal rules](../../../marivo/analysis/materialization/frame_terminal_fusion.py) ·
[Analysis algebra](algebra-theory.md#当前编译器已实现的优化通道)

`QueryPlan` owns executable stage layouts; lowering and physical rewrites return
that plan together with stage-ID-associated Ibis/check payloads. Native execution
programs retain their finish rules, independently of logical-read provenance and
historical rewrite members. Actual returned carriers determine local effective
types through the existing shared rules.

Every logical binding keeps full keys, types, presence and required checks. Consumer counts
control sharing/release; self-combination reads one shared input while retaining
both consumers. Preparation checks and demanded numeric flags retain their source
or formula owners and finish before downstream projection/Top-0 can hide failures.
Conditional branches retain their existing demand policy. When a completed
reduction supplies demand-aware flags, the formula remains local so that a
source-wide check summary cannot reject undemanded branches or coordinates.
Checks on the same source relation share a multi-column aggregate summary;
source completion dispatches each retained obligation once. Summary-only rows
carry required failures even for empty data and are removed before public output.
Compatible stored handles share exact Store/Session/Artifact input identity;
equal fingerprints or names cannot substitute an input. Completed data contains
no source graph, internal aggregation state or semantic object.

Fixed memory inputs reuse established key facts while preserving independent
rows and frozen-attachment obligations. Newly read stored inputs validate their
keys before establishing facts for this reading's downstream consumers. Bounded
stored pages retain page-local checks; full reads also detect cross-page repeats.
No saved checksum or historical compiler fact substitutes for those checks.
Each exact scheduled input is read once and adapted without an intermediate
complete-data carrier. The scheduler holds data through its actual consumers;
method history retains validated immutable payloads separately. Terminal memory
roots and public exports keep their independent ownership and isolation copies.
After source cleanup, method facts fold in producer/operand order, with each
node's own facts before inherited facts and exact-origin conflict checks.

An ordinary-axis population_from bridge projects complete joint keys, then feeds
an explicit new source dependency through qualified parameter transport. Fixed
selections do not rerank against changed sources. Their new source values can
change, with no cross-read snapshot promise. Source-only relation qualification
is separate from fixed Frame inputs and local combination.

Internal verification can pass an immutable `OptimizationPolicy` when
completing an authored Frame. The default enables the registered optional
rewrites. The disabled policy exercises the remaining schedule, and per-rule
controls isolate individual rewrite decisions. Both schedules complete the
same binding, source and result obligations. Policy comparisons retain the
numeric kernels selected by source and method qualification. Sample ablation
keeps the qualified native sample finish and computes its folds separately.
Shapley cache ablation recomputes captured summaries with the qualified
numeric kernel. The stage transport view records complete keys, check slots,
support markers and ordered witness components.

## Store generation and data layout

Store 30 is under `<project_root>/.marivo/analysis/generations/v30/`.
The `marivo.frame_output/v18` protocol stores values, complete axes, independent
presence, typed frozen interval/calendar/map attachments, receipts and result
metadata. All analysis artifacts are Frame commits. Each stored Frame exposes
its identity and source-read metadata directly.

Method facts distinguish level, absolute and relative targets, retaining their
output paths and observed versus newly evaluated parent totals. The same atomic
commit can also own attribution recipes and key-only Population snapshots.
Each endpoint keeps the keys from its own evaluation, including when both
endpoints evaluated the same Population expression at different times.
A level attribution consumes the selected endpoint. Change attribution consumes both.
Recipes contain closed observation inputs and references to published Metric
definitions. Reopen and fixed-data reads leave these inputs inert. Explicit
attribute loads the exact pinned semantic version and the needed payloads,
then binds the original observation and new classifications.

Actual row order is data: writers/readers do not reconstruct it by key sorting or
a second display-order field. Top order and left-first/right-only combination
order survive batching, persistence and reopen. Parquet row groups, compression
and batch profiles retain their owning storage implementation; no public
row-group setting or codec extension registry is added.

Older generations remain unchanged alongside a newly initialized current Store
in the same project. There is no migration or cross-generation data read. Each
version writes its own generation; Session names, IDs and Artifacts are independent
and are never merged or resolved across generations. An invalid current Store
still fails validation and cannot be replaced through initialization.

`get_or_create()` and `recent()` discover older Store paths through filesystem
metadata only and emit a Python warning once per project, current generation and
observed older-path set in each process. File mtime is not the last business write
time. Discovery does not inspect older schemas, count Sessions or create a manifest.
`recent()` returns only current history, including an empty page when the current
Store is absent. `resume()` and `inspect()` raise `SessionNotFoundError` when the
current Store or ID is absent; older paths add repair guidance without claiming
that the requested ID belongs to any of them. These reads create no Store.
Doctor reports retained older paths on every invocation and validates the current
Store through its owning validator.

Export required old results with a compatible Marivo environment. Old generations
are retained by default with no automatic cleanup. After verifying an export and
confirming that the original history is no longer needed, users may explicitly
archive or delete the old generation themselves.

## Concurrent writers and atomic publication

Evaluation produces complete data and metadata before the existing writer guard
admits a publishing Run. Publication allocates Artifact identity, writes owned
files/receipts, and atomically commits the complete manifest and Run success.
No partial successful Frame commit is visible.
Memory results and prior commits remain usable after publication failure.

Retain the existing Store writer guard, resource journal and success transaction.
Failures clean only their Run's resources. Reconciliation settles an unknown
commit through its original transaction and identity. Without a request key,
stored persist returns the original commit, and a repeated memory publication
can create a new commit from captured values. Retain the returned Session and
Artifact IDs for exact reopening. If an unkeyed Artifact ID is lost, recover
the Session and inspect `session.persisted_frames()` before selecting the exact
commit. New writes go through the Session writer guard and reconciliation.

For recoverable publication, bind a nonempty UTF-8 `request_key` to one immutable
output request. `frame.persist(request_key=key)` returns the first committed
`AnalysisFrame` for that key in its exact Store and Session, including its values,
metadata and description. The key is case-sensitive. A fresh key explicitly
publishes a new commit, including from a stored Frame. Competing keyed writes
can evaluate before publication. They wait for the writer and resolve the key
again before admitting a Run. A retry of an already committed key uses metadata
only. The Store 30 success transaction binds the key digest through its existing
unique Session invocation index. Existing v30 Stores and v18 results remain readable.

`mv.session.find_frame_reference(session_id, request_key)` selects the current
project Store and reads the exact Session's commit metadata. It takes no writer
guard and performs no Session recovery. SQLite may open its WAL coordination
files. Lookup returns `None` if there is no commit
in that Session for the key, or a `FrameReference`. A missing Session, an
inaccessible Store or conflicting metadata raises a structured error. Check the
key before reconstructing source inputs. On a hit, reopen its exact
`artifact_id` with `session.persisted_frame(...)` after resuming the same Session.

## Resource lifetime and native cancellation

Each evaluation owns its source connections and reuses them by datasource
within the same project and credential scope. It releases graph bindings and
backend connections after their final consumers. Fixed data does not retain
those resources. Existing native
query-timeout/cleanup contracts apply to source reads; a caller row limit is not
a scan bound or an end-to-end deadline. A cleanup failure is reported through the
owning structured error. No new timer, automatic route retry or cancellation
control channel is introduced by Frame carriers.

Complete memory data is independent of old files after stored.compute. Deleting
old payload later does not invalidate that memory root or its new persistence;
a fresh full read from the old stored root still fails. Strong lifetime ownership
does not guarantee the external Store remains available.

## Errors and recovery

Errors state expected input, received input and a repair from real state.
Cross-Session ownership, foreign exact handles, incomplete maps, incompatible
types/units/time, invalid value names and actual data integrity fail at their
earliest information-complete boundary. Construction never reads rows to guess
an answer. A strict source failure cannot become a missing cell or be hidden by
an output projection. Missing stored IDs use ArtifactNotFoundError; malformed
protocol/coordinates are format failures, not a non-Frame-kind guess.
Invalid plain DataFrame input or reference repairs require a corrected call;
saved storage access failures require restoration of the exact committed backing
before retrying. Session writer conflicts point to the operation being retried.

Save Session ID and `saved.artifact_id`. Resume the same Session and call
`session.persisted_frame(artifact_id)` with the exact string. This opens commit
metadata without Catalog/model/source access or a payload scan. It does not
instantiate original source objects. Missing or corrupt saved data fails with
a repair that identifies the original backing.

## Committed Frame discovery and descriptions

`frame.persist(description=None)` optionally records the caller's purpose in the
same atomic commit as its data and metadata. The text is preserved unchanged and
belongs to the commit, not the computed result or expression identity. Stored
Frames expose read-only `description`; pending and memory Frames require an
explicit persist first. Repeating unkeyed stored persist with omitted/None or the same
description validates and returns that commit. A different non-None description
fails. Publish a derivative or pass a fresh `request_key` to save a new commit.
New commits use their own explicit descriptions.

`session.persisted_frames(*, limit=20, cursor=None)` returns immutable
`PersistedFrameSummaryPage` items with `artifact_id`, `committed_at`, optional
`description` and the existing complete `FrameSchema`. It reads only successful
current-generation commits from that Session, in one SQLite metadata snapshot,
ordered by `(committed_at, artifact_id)` descending. Limits are 1..100, excluding
bool. Cursors bind Store, Session, operation and page size; continue with the same
limit. Pages do not freeze history across requests; discover new commits from
the first page. Empty Sessions return empty pages.

Discovery validates selected commit metadata without result-file reads, Catalog
loads, source access, recovery, publication or Session updates. Corrupt metadata
fails rather than disappearing from the directory. Summary and page cards show
bounded descriptions, output names and axis names/roles; typed schemas remain
complete. A Session summary with saved Artifacts points to resume and discovery.
Descriptions are caller claims, not proof of business meaning or freshness.
Missing descriptions are explicit; ambiguous candidates require further
inspection or caller selection. Open a selected `artifact_id` through the
existing `persisted_frame(id)` and inspect its schema, lineage or saved evidence.
The directory does not establish which tool invocation created a candidate.

## Metadata opening, complete display and paged export

Pending Frame.show discloses captured structure and pending operations without
parent row reads or schema preparation. Completed show displays all fixed rows
with pandas formatting and includes inputs/operations and actual source-read
summaries; stored cards add commit time and a source_reads pointer. A stored show
reads complete saved data and required coordinates, without loading method payloads
or accessing sources.

read_page resolves only necessary coordinates and validates consumed file receipts,
selected field physical types/nullability/numeric constraints, page-local complete
keys, unique required coordinate resolution and required presence relations. It does
not certify cross-page uniqueness, unread semantic fields/rows or the complete
calendar domain/mapping. A consumed file's receipt mismatch fails even when the
changed bytes belong to an unreturned row. No full-export/head, sampling, silent
fallback or cached prefix may replace a bounded read.

read_page always retains full axis keys and readable coordinates, with optional
full-name value/presence projection. Primary reads use selected columns and
bounded batches; coordinate lookup scans fixed batches and retains only required
records. Detached pages retain no whole parent Arrow buffer, coordinate directory,
reader or method facts. Stored totals come from receipts; source-read summaries
come from captured metadata. Receipt hashing and coordinate lookup may
scan whole files, so bounded memory does not imply bounded total I/O. Captured
read_stats records actual decoded/checked data rows, coordinate rows and receipt
hash bytes. It does not measure peak memory or all disk I/O.

An observation with several output calendars stores a separate frozen
directory for each axis. Recovery uses the saved axis keys, timezone, bucket
interpretation and selected boundaries. Internal calendar samples are reduced
before output publication, so reopening the Frame does not execute the Metric
or reapply any source filter.

`read_periods(target, limit=1000, cursor=None)` reads frozen calendar/interval periods,
paired endpoints or consumed time-comparison correspondences from a complete memory or stored
Frame. The target is a current time `FrameAxis` or `FrameComparison` from the exact input; ordinary
targets reject. `FramePeriodPage` retains only the selected immutable records and the endpoint
records those items consume. Period keys use the complete ordered key of the target axis and can be
joined to that axis's schema key slots in `read_page().coordinates`. The directory is not reduced
to rows still present after filtering. Calendar records return saved keys, typed labels, ordinals, selection, cutoff and timezone;
interval records retain saved endpoints; paired missing endpoints do not
carry an invented reason. Comparison periods preserve their stored missing reason separately from
row presence. Cursors bind the exact input, target, result version and limit. Statistics count
decoded coordinate records and receipt-hash bytes; receipt checks and endpoint lookup can scan
files, so page size is not a total-I/O bound.

Persisted descriptors include structure, lineage, evaluation/input/operation facts,
complete immutable source_reads and owned payload descriptors. Opening validates
commit ownership/version, closed metadata and receipt locations without payload,
Catalog, model or source reads. source_reads uses the loaded descriptor directly.
Publication atomically commits the complete manifest. Unknown acknowledgement is
confirmed by exact manifest equality; no separate audit collection is queried.
Cold recovery and fixed derivatives use complete saved metadata without
requiring ancestor Artifacts. Explicit attribution uses the retained
observations and frozen keys under the resumed Session's datasource resolver.

Stored `to_pandas()` validates all current data, complete key uniqueness, all
related coordinates and mapping authority. Memory exports reuse their established
key facts. Neither consumes complete method
payloads. It returns isolated flat coordinates, full value names and independent
presence columns with empty attrs. FramePage.to_pandas only copies this page,
also with empty attrs. Both use the same layout and coordinate decoding. Clients
read interpretation from schema/layout and exact coordinates. Complete stored compute/fixed-input evaluation
consumes data, required method facts and captured metadata. Neither boundary proves
business completeness or current source state.

`method_facts` explicitly consumes complete immutable explanation payloads only,
validating the owned descriptors, structure, digest and numerical consistency;
it does not read primary rows, Catalog, model or source. Pending access requires
compute/persist first. A fact's bounded show/repr operates in memory after that
read. Stored compute and evaluated derivatives consume current data and complete
method facts. A missing/corrupt method payload can leave metadata, previews and
current-data export usable while full consumers fail. Cards show only count,
bounded origins and the getter pointer, never full parents/coordinate rows.

All Frames use `marivo.frame_output/v18` and `frame.v18` under
`.marivo/analysis/generations/v30/`. Method files share the existing data receipt,
atomic publication/readback and unknown-commit reconciliation. A saved derivative
owns its exact inherited payloads; deleting the original Artifact does not force
an origin lookup or source/calendar rebuild. Origin explains the original total,
not a freshly filtered or aggregated decomposition.

## Independent report access

The [project read service](read-service.md) opens an existing current-generation
Store and exact committed Frame without activating a Session. It validates the
same commit ownership and consumed receipts as local reads. Each HTTP report
contains all ordered rows and saved periods for its current time targets.
Internal batches reuse the local readers and share the HTTP deadline and
byte budget. The report uses saved interpretation and source-read metadata
and skips method payloads and the current Catalog.

Plain pandas results use `mv.persist_dataframe(table, project_root=...)` and
independent immutable Parquet snapshots under `.marivo/server/dataframes/`.
They require no Analysis Session or Store. `saved.ref.to_dict()` exports an
AnalysisFrame reference including Store identity; plain-table publication returns
a DataFrameReference with its resolved absolute project_root and result_id.
Pass `request_key=key` to bind one immutable output request in that project. The
complete snapshot precedes atomic publication of its write-once request receipt.
Competing saves of the same key return the first committed reference. Both key
lookup and exact v2 reads require the committed receipt for keyed snapshots. A
retry can discard that key's abandoned staged files before saving a new snapshot.
`mv.find_dataframe_reference` reads the receipt and snapshot metadata without
reading rows. A missing receipt returns `None`. A missing snapshot behind a
committed receipt signals storage loss and requires restoring that exact snapshot.
The DataFrame key scope is independent of Frame keys. Omit the key to generate a
new reference each time.
`mv.read_dataframe(reference)` reads that
identity locally into a detached immutable DataFrameResult with saved UTC commit
time, logical row count and ordered Arrow schema. Its `to_pandas()` returns an
isolated complete table with Arrow-backed types, empty attrs and a default
RangeIndex. Reads close files before returning, create no state and need no
Session, Catalog, source or HTTP dependency. Reads use only the captured project
path, independently of working directory and MARIVO_PROJECT_ROOT, with no location
override or relocation fallback. The captured path must be accessible locally.
Complete reads use memory
proportional to the full result and never recalculate a missing/corrupt snapshot.
The HTTP v2 service reads these fixed identities independently of its separate
current Catalog browsing and reload operations. Plugins own
analysis programs, date parameters, report versions, text and refresh execution.

## Execution diagnostics and usage telemetry

Execution diagnostics are always-on project-local JSONL in
`.marivo/logs/execution-YYYY-MM-DD.NNN.jsonl`. They record governed source reads,
connectivity probes, registered provider statements and terminal SQL, including
submission before driver calls, completion outcomes and operation-specific consumed row counts.
See [Datasource execution logs](../datasource/sources-and-execution.md#execution-logging-side-effects).
Governed source records retain compiled Ibis SQL and its purpose/source identity.
Generated-only SQL, unregistered backend setup and schema reads, and Store
persistence SQL are outside coverage. Operation/project context propagates into
connectivity workers.
Inherited operation context carries the canonical project root.
Source evaluation runs before publication admission. Publication Run identity
belongs to the Store, and local pandas stages do not write execution-log records.

Each newly emitted record has `schema_version: 2` and a sink-owned `runtime`
object: `marivo_version`, `python_version`, `python_executable`, `package_path`
and `process_id`. Version, executable and package path share the facts used by
the current environment fingerprint. Identity is captured lazily and cached per
PID, and a child process refreshes it. Every record carries the complete identity,
so reading a tail or rotated segment does not require locating a startup event.
Caller context cannot override runtime or schema version. Identity capture remains
inside logging failure isolation.

These fields identify the declared software version, interpreter, package path
and process, not the package's content hash, a data snapshot or build attestation.
Equal development versions and paths do not establish equal code. No Git scan,
subprocess, environment dump or installation-directory hashing is performed.
Doctor describes the current environment, not historical events. Existing lines
are not rewritten; missing runtime means unknown historical identity. A file can
contain both old and new records, interpreted by each line's schema version.

Diagnostics do not admit operations, prove remote termination or authorize
publication. Independently configurable usage telemetry excludes SQL text and
exception messages; disabling it does not disable execution diagnostics. Bound
credential values, returned rows and exception locals are excluded from these
logs. Credential failures retain error type without a potentially sensitive
message; other errors use the bounded redacted backend summary.

Usage telemetry accepts only `on` and `off`, defaulting to `on`. The
`MARIVO_TELEMETRY` environment variable overrides `[telemetry].enabled` in
`marivo.toml`; invalid environment values are ignored, while invalid project
values fail configuration validation. `ProjectConfig.telemetry_enabled` and
`ProjectConfig.telemetry_mode` retain the parsed boolean and on/off setting.
When enabled, every public Analysis DSL operator in `analysis.operators` emits a
completion event for an explicit call. This also covers Population construction
and set operations, Frame axis and column binding, and Column arithmetic,
comparisons, predicates and statistics. These events measure the Python call that
captures the expression. Explicit `AnalysisFrame.compute()`, `persist()` and
`to_pandas()` emit correlated start and completion events, with timing for the
whole execution boundary. DSL events omit operand values and result rows.
Frame and Column calls use their captured project and Session, including invalid
method signatures. Population constructors use the project captured by their
semantic inputs or factors. Unbound constructors use the current project.

Delegated and internal-load calls omit success events but retain eligible failures
with their parent operation identity. For example, a successful `compute()` inside
`to_pandas()` adds no events, while a failed evaluation can record both the nested
failure and the export failure. Same-capability wrappers do not duplicate events.
Lightweight instrumented reads emit failures only. Semantic references emit no events.
Ontology authoring and loading record failures through the same operation schema.
Public operations declare instrumentation at their callable definitions. Disabling
telemetry preserves execution-log operation context and skips usage attribute
preparation. The usage event sink loads on the first eligible event.

The sinks share private append/rolling primitives while retaining separate content,
directories and enablement. Execution logs roll by UTC day and approximately
128 MiB; individual records are not truncated. Cleanup preserves the current day
and unrelated files, retains 14 UTC days and caps managed historical files at
1 GiB. This is not a whole-directory hard cap. Directories/files use 0700/0600.
Logging failures never replace the execution result/error; rate-limited warnings
and recovered-write drop counts disclose failures.

## Implementation map

[session/core.py](../../../marivo/analysis/session/core.py) owns the public Session;
[frame_plan.py](../../../marivo/analysis/compiler/frame_plan.py) and
[graph_plan.py](../../../marivo/analysis/compiler/graph_plan.py) own preparation.
[frame_evaluation.py](../../../marivo/analysis/materialization/frame_evaluation.py)
evaluates runless complete results; [graph_execution.py](../../../marivo/analysis/materialization/graph_execution.py)
schedules stages. [frame_services.py](../../../marivo/analysis/materialization/frame_services.py)
holds local ownership without a producer Session.
[terminal_publication.py](../../../marivo/analysis/materialization/terminal_publication.py),
[store.py](../../../marivo/analysis/materialization/store.py),
[writer_guard.py](../../../marivo/analysis/materialization/writer_guard.py) and
[reconciliation.py](../../../marivo/analysis/materialization/reconciliation.py) own publication/recovery.
[graph_reading.py](../../../marivo/analysis/materialization/graph_reading.py) owns
metadata/preview/complete readers; [pandas_export.py](../../../marivo/analysis/materialization/pandas_export.py)
owns isolated export.

## Captured semantic lineage

Completed result metadata includes immutable, non-executable semantic column
lineage and current-result interpretation. Pending Frames derive facts from explicit inputs and
operation bindings; compute, publication and cold recovery preserve them. Store 30 / output v18
requires the complete value/axis/presence directories, fixed selections, typed value contexts,
alignment/comparison/decomposition relations and their captured identities. Missing or
invalid saved lineage is an integrity failure, rather than empty lineage. A saved
derivative owns its complete lineage without requiring ancestor artifacts or the
original model. Reading frame.lineage does not consume rows, coordinate attachments,
method payloads, or source connections. Older Store/output formats are not migrated.

The schema saves named/derived statistic input snapshots and share contexts along
with endpoint alignment relations. Reopening rebinds public relationship input IDs;
input names and per-operand origins remain captured snapshots, even when those
input columns or the original model no longer exist. Missing required interpretation
fields or dangling current references are integrity failures. Store 24/output v13
results require a compatible environment; no migration or dual-read path is provided.
