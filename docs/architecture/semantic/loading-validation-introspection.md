# Semantic Loading, Validation and Introspection

Loading establishes a coherent semantic project. Readiness, online validation,
ordinary preview and analysis execution answer different questions; no
single success flag covers all of them.

## Project selection and loading

```python
import marivo.semantic as ms

catalog = ms.load(workspace_dir=project_root)
orders_entry = catalog.get("entity:sales.orders")
assert orders_entry.kind == "entity"
orders = orders_entry
revenue_entry = catalog.get("metric:sales.revenue")
assert revenue_entry.kind == "metric"
revenue = revenue_entry
catalog.get("metric:sales.revenue").show()
```

workspace_dir is an exact workspace root. If omitted, root resolution uses
MARIVO_PROJECT_ROOT, the nearest ancestor manifest, then cwd. Local models and
configured external model roots form one load scope. Duplicate identities fail
with both declaration locations; later roots do not override earlier ones.
`domains=None` or an empty sequence loads all domain directories. A domain name
or nonempty sequence selects those directories without automatic dependency
expansion. Include every domain required by the selected declarations.
Filtered Relationship references may warn. A Dimension or TimeDimension
requires its owning Entity in the selected scope. Unresolved required Metric
dependencies also fail loading.

Each successful strict load has a project semantic version. Its manifest
records the model roots by project-relative path, the domain filter and the
SHA-256 of every executed datasource, semantic and relative-helper file, using
the exact bytes Python compiled. `catalog.version` is `sha256:` over that
manifest, fixed at load and read without disk access. Equal files and scope give
the same ID in any directory; a comment-only edit gives a new ID; a domain filter
differs from a full load; `models/ontology.py` is excluded. The load registers
the version in `.marivo/semantic/versions/`: SQLite (WAL) rows with a local
sequence, the previous version of the same scope as parent, first-seen time,
Marivo version, file and object counts, plus zlib-compressed content-addressed
blobs written atomically. A repeated version writes nothing; concurrent loads
register one row. A project without authored files gains no state. When the
store cannot be written the Catalog is still returned with its version, and a
`semantic_version_unregistered` warning is recorded and emitted.

`ms.versions(workspace_dir=...)` lists registered versions newest first as a
`SemanticVersionList` of `SemanticVersion` items (label `v<seq>`, ID, parent,
roots, domains, first-seen time, Marivo version, file and object counts); it reads
only the store and never creates `.marivo/`. `ms.load(version=...)` accepts a
listed `v<seq>` label or complete `sha256:` ID, rejects prefixes and a combined
`domains`, verifies every blob hash, restores the files under
`checkouts/<id>/` (reusing a complete restore) and loads them with the current
project root, so the current datasource credential configuration applies.
Recomputing the manifest must reproduce the requested ID. It never falls back to
workspace files: an unknown version raises `semantic_version_not_found`, a damaged
store `semantic_version_corrupt`, and a version the installed Marivo cannot load
keeps the original diagnostics plus the Marivo version that first registered it.
Relative datasource paths such as a DuckDB file resolve against the working
directory exactly as they do for workspace loads. `mo.load` still reads the
current `models/ontology.py`.

Loading is strict. Any datasource or semantic declaration failure raises
`SemanticLoadFailed` with every collected diagnostic, and no Catalog is
returned; there is no partial Catalog. Fix the reported files and load again.
Duplicate datasource identities in failed files still reject the load. Diagnostic deduplication
preserves distinct exception causes even when their outer message and location match.

The loader inspects restricted source, captures declarations, resolves complete
references and validates organization, kind, dependency cycles and expression
contracts. It does not connect, inspect source schemas, prove key uniqueness or
run business queries. Entity/Source and field Ibis bodies remain restricted;
Measure/Metric declaration functions are captured without invocation. The
loader resolves an Entity's typed forward `default_time` and validates its
kind and ownership. Resolved source reductions capture their explicit or
inherited contribution field or the absence of one. This definition binding
requires no business-data reads.

Compilation owns an incremental definition graph, source trees and resolution
caches for one load. Declaration capture, Entity checks and load diagnostics
can share the parsed tree for a model file. Physical definitions are assembled
once. Validated declarations append their facts and dependencies in publication
order. Physical resolution can be reused within that load. Derived identities
are refreshed as declarations are published. Failed loads discard this private
state. Final publication copies and freezes the completed graph.

Each load assigns a fresh synthetic Python package to each semantic and datasource
root. Concurrent loads never share model module names, and a reload never purges
another load's modules. Within a strict load, imported model files execute once.
Successful and failed strict load modules remain in `sys.modules` until process exit;
frequent reloads in a long-lived process therefore accumulate modules. Namespace
identifiers are execution details, not semantic identities or definition fingerprints.
Partial loading discards newly imported datasource modules from failed execution
batches so later declarations cannot reuse half-initialized modules.

Model-to-model imports use relative syntax within one domain or datasource
directory, for example `from .fields import amount` or
`from .helpers.constants import LABEL`. Cross-domain and external-root semantic
dependencies use `ms.ref.*`; Python imports do not expand the selected domain scope.
Loading never changes `sys.path`. Absolute model imports such as
`from datasources import warehouse` are unsupported, even if the caller's environment
happens to resolve them. Standard-library and installed dependencies keep normal
absolute imports. Execution uses the caller's Python process and permissions.

Load diagnostics lead with the authored file and line when available. Python
errors retain their original traceback on `error.traceback`. The semantic check
CLI prints concise diagnostics by default. Use
`python -m marivo.semantic.check --traceback` to include full traces in text or
JSON output.
With `--readiness`, load errors report a blocked status with the load diagnostics
once. Readiness checks run after a successful load.

A new load executes model files and their relative imports from current Python
source in its own namespace, bypassing authored bytecode caches. Semantic
expression compilation uses the same source bytes as module execution.
Ordinary imported dependencies retain Python module caching; restart Python after
package upgrades or changes to those dependencies when import state could be stale.

An existing Catalog retains its loaded scope. Changing cwd, environment variables
or a same-path file does not mutate that Catalog or an already closed expression.
A new load establishes a new scope; see [definition identity](semantic-object-model.md#context-and-immutable-definitions).

## Catalog consumption

`ms.load(...)` and `session.catalog` return the same `SemanticCatalog` type.
The first loads the requested project/domain scope; the latter uses the Session's
saved project and domain selection. Concurrent first access on one Session
initializes its Catalog and source owner together; failure leaves initialization
retryable. Later loads do not update another Session. They may be different
snapshots, but there is one discovery/lookup contract. Its canonical Help owners are
`semantic.semantic_catalog.search`, `semantic.semantic_catalog.get` and
`semantic.readiness`. `analysis.inputs.catalog` explains acquisition and links
to these native owners; it does not register parallel Catalog methods.

Loading builds the exact identity index. Definition details are projected from
the captured graph on demand. The first search prepares its documents from
that same graph, and later searches on the same Catalog reuse them.

Use `catalog.search(query, kind=..., domain=..., entity=..., limit=10)` to discover
business objects. Omit `query` or pass `""` to list all objects in the loaded
Catalog scope, ordered by canonical identity, without model calls or text-search
candidate-window limits. `catalog.search()` browses all kinds;
`catalog.search(kind="metric")` browses Metrics. Add `domain="sales"` or
`entity="sales.orders"` to narrow the list by owning domain or full Entity path.
These filters do not load additional definitions.
Every page contains immutable typed semantic objects, captured scope, explicit
filters, query matching records, retrieval metadata and a continuation cursor.
Each call returns one page, with a default `limit=10`; `limit` accepts any positive
integer. Follow `next_cursor` with the same query and filters until it is `None`
to enumerate all results. For empty-query browsing, `candidate_count` is the
complete filtered count in the loaded scope. For text search, it counts the fixed
candidate pool, not every possible semantic match. Display budgets do not change
`items` or `next_cursor`; `.to_dict()` retains the full API page. Stale cursors
fail explicitly instead of silently reranking.

`print(page)` displays the same bounded current-page card as `page.show()`,
including displayed and omitted row counts, `next_cursor`, and the declared
datasource identity on each displayed Entity row. `repr(page)` is a single-line
summary. Use `page.show(max_output_bytes=None)` to display all current-page rows
or `entity.definition.datasource` to read one Entity's captured binding.

```python
page = catalog.search(kind="metric", limit=100)
while True:
    for metric in page.items:
        print(metric.id, metric.name)
    if page.next_cursor is None:
        break
    page = catalog.search(kind="metric", limit=100, cursor=page.next_cursor)
```

`catalog.get("metric:sales.revenue")` retrieves one canonical `kind:path`
identity. Alternatively pass one uncomposed `ms.ref.*` lookup symbol, such as
`catalog.get(ms.ref.metric("sales.revenue"))`. The lookup resolves the symbol's
identity in this Catalog; composite Deferred expressions are not identities.
It returns a closed union: check `entry.kind` before using specialized
members and consume the object directly. Domain/Datasource have no arithmetic
operations. Business calendars use ordinary fields and externally chosen
explicit ranges; they have no specialized Catalog object.

```python
page = catalog.search("accepted revenue", kind="metric", limit=5)
print(page)
entry = catalog.get("metric:sales.revenue")
if entry.kind == "metric":
    entry.show()
    revenue = entry
```

`entry.definition` retains complete captured metadata, including time bindings
and authored context. For a Catalog Metric, `definition.formula` uses single-line
display notation. It shortens semantic names where unambiguous, shows the
effective contribution time, and retains sample axes and non-default parameters.
For example, `amount.sum(time=paid_at).per(paid_at).mean()` uses the exact
represented `paid_at` values as samples and averages the completed group sums.
The formula is display text, with no executable syntax or identity contract.

`definition.explanation` describes the calculation in English from the same
captured graph. For a sample mean it identifies the sample domain, the inner
calculation and the equal-weight mean of valid sample results. The authored
business meaning remains in `definition.context.business_definition`. Both
display fields come from the loaded snapshot. `definition.time_bindings` retains
each branch's canonical clock identity and its provenance or reason for absence.
`definition.null_rules` covers both source and sample reducers.

`.show()` is a bounded projection. Python JSON and HTTP Catalog detail expose
the formula and explanation as strings alongside the captured facts. Query
scores and snippets belong to pages. Computing kinds implement explicit typed
operations.
`entry.related("dependencies")` and reverse navigation use the full loaded
Catalog scope, independently from discovery filters. Known unloaded identities
are disclosed separately as `outside_scope`; navigation does not auto-load them.
A new load acquires current same-path definitions; existing entries retain their
captured snapshot.

### Search configuration and derived state

Without model configuration, text search is lexical. Configure
`[semantic.search]` with `mode = "hybrid"`, `embedding_model`, a pinned
`embedding_revision`, `query_prefix`, `document_prefix`, `max_tokens`,
`batch_size` and `candidate_window` to enable multilingual vector recall.
`[semantic.search.relevance]` requires a project-specific `calibration_id` and
`min_similarity`; optional reranking also requires `min_reranker_score` and
`[semantic.search.reranker]` model/revision/length settings.

Install the `semantic-search` extra and explicitly prepare the pinned model in
the environment's Hugging Face cache. Runtime model loading is local-only and
does not download weights. `ms.load` freezes configuration and does not run
inference. Only configured text search loads models, encodes missing documents
and queries, and optionally reranks. Model failures and required input beyond
the token budget raise structured semantic errors.

Both recall channels apply explicit filters before their top-k windows. RRF
combines ranks. Within those filters, exact canonical IDs and paths rank first.
Complete matches to an object's own `ms.ai_context(aliases=[...])` rank next in
canonical ID order, ahead of ordinary relevance hits. Whole-phrase matching uses
Unicode NFKC, whitespace folding and case folding. The fixed ranking includes
every exact alias hit in both modes, independent of candidate windows and
relevance gates. Shared aliases can match several objects. The first match
snippet identifies the alias. Follow the result's canonical ID for exact lookup
and inspect the captured definition to decide whether it fits the question.

Each hybrid document vector encodes one budgeted projection of the captured
definition. The core holds the kind, readable name, authored business definition
and own guardrails. Qualifiers, such as real contribution clocks, conditions and
units, come before described direct dependencies. A formula or expression is a
fallback for an object without a business definition. More specific dependencies
come before broad Catalog context, and ties within a dependency group prefer
fewer direct consumers in the loaded graph, then canonical ID. Domain context and
aliases use the remaining budget. Canonical IDs and paths still drive exact
identity matches. Lexical recall and source excerpts use the complete captured
search projection.

Packing measures the tokenizer input, including configured prefixes, the model's
default text prompt when present, and special tokens. For embeddings the limit is
the smaller of `max_tokens` and the encoder capacity. Optional blocks fit whole or
are skipped as the packer considers the next one. A query or core that exceeds the
limit raises `input_length` with the required token count and effective limit.
Use a shorter query, author a concise definition and guardrails, or configure a
model and budget that accommodate the input. A short definition in the
operators' language can express the population, numerator and denominator or
unit, and the key business boundary. A dependency can declare the business
meaning of its own field.

When configured, the reranker packs each query/document pair with its own
tokenizer and effective length. Lexical evidence can move a dependency earlier
within the dependency group. Ordinary lexical and vector candidates follow the
configured relevance rules. Exact alias hits supplement the final ranking
without increasing the rerank inputs. A hit added solely by alias equality
carries a score of zero and empty recall channels.

The shared search projection omits Entity source expressions, which can contain
private file or HTTP locations. Python Catalog details still retain the captured
expression.

Rebuildable vector, index and fixed-ranking caches live in
`<project_root>/.marivo/semantic/search/`. Index keys bind the captured documents,
scope and model input settings. Vector keys capture the exact packed text,
recipe, effective limit and model revision. Different scopes may reuse a vector
for the same model input. After a ranking version changes, restart affected text
pagination with the same query and filters. Measure project relevance again
after a projection, prefix or model change and record the thresholds with its
`calibration_id`. These operations read local semantic metadata and derived
search state. Readiness and runtime checks own business datasource access.

Catalog acquisition and browsing use the explicit Python operations above.
The [project read service](../analysis/read-service.md#read-current-semantic-definitions)
also exposes a current Catalog snapshot for HTTP object browsing, search, definition
detail and dependency navigation. HTTP text search uses the same captured documents,
project search configuration and ranking as Python Catalog search. An explicit reload
atomically replaces the snapshot and its search settings after a successful isolated
load. Failures retain the previous snapshot.
Saved AnalysisFrame and plain DataFrame reads remain independent of the current Catalog.

## Validation boundaries

| Operation | Reads | Establishes | Does not establish |
| --- | --- | --- | --- |
| ms.load | Project Python and configuration | Static project/dependency coherence | Physical types, external health, numerical execution |
| catalog.readiness | Loaded definitions and physical dependency closures | Ready physical requested inputs and closures | Backend/method qualification or business completeness |
| catalog.preview | Explicit bounded current source scope | Scoped runtime values; ordinary Metric preview is approximate | Whole-source correctness or ordinary readiness promotion |
| catalog.validate | Current physical schema; scoped data only for explicit checks | Entity outputs, field bindings, numeric and temporal type contracts | Persistent readiness, business meaning or universal match coverage |
| Frame.compute / persist | Explicit prepared analysis dependencies | Actual admitted computation; persist also commits it | Unrun providers, installed packages or release qualification |

Readiness accepts selected named objects,
including declared Measures and Metrics, and expands their physical dependency closures.
Requested and checked identities remain distinct in the report. Structured repairs
list actual dependency candidates; derived expression selection is not execution proof.
analysis_ready_inputs includes only directly requested physical objects whose
closures have no blocker. Dependency refs remain diagnostic inputs. Warnings
and blockers stay on the same ReadinessReport.

## Runtime preview and online validation

Build preview scopes with md.partition, md.time_range or md.unpruned. Positive
row guards and requested native timeouts bound acquisition; a returned-row limit
is not a scan bound or complete-call deadline. For catalog.preview and
catalog.preview_many, limit must be an integer from 1 to 100 inclusive and
bounds retained preview rows per result. The scope.max_rows acquisition guard
is independent. Invalid limits raise a structured SemanticRuntimeError before
connection acquisition, with the accepted bounds and a repair. Multiple dependency
Entities use an ordered sequence of `(Entity, AuthoringScope)` pairs. JSON preview can supply explicit non-secret
source_parameters as `(Entity, parameter_mapping)` pairs. A single Entity scope
still accepts one AuthoringScope; source_parameters always explicitly names its Entity.
Duplicate, missing and unrelated Entity pairs fail before source access. Ordinary preview reads the current datasource and does not
persist a general validation checkpoint.

Ordinary Metric preview supports source reductions/formulas on DuckDB, PostgreSQL,
MySQL, Trino and ClickHouse. It reuses datasource metadata inspection and physical
scope preflight before business reads; a batch preflights every input first.
Known partition fields with captured partition-value evidence require an explicit
complete partition scope or a supported temporal range. Unknown partition state or
unavailable partition values permit explicit `md.unpruned(...)` as the deliberate
broad-read fallback; supported temporal ranges are also available. No latest
partition is inferred, and no business-table scan discovers partition values.
Physical predicates apply before the authored Entity body. A valid predicate is not
proof of actual optimizer partition pruning or small scan cost.

Each dependency Entity contributes at most `min(scope.max_rows, 10_000)` output
rows after its authored relation. Aggregation, sorting or deduplication inside an
Entity can therefore process more physical rows. The unordered subset is not a
representative sample, a full-source estimate or a basis for scaling totals.
Exact and explicit approximate reducers retain their algorithm contracts on that
subset. Reducers require a qualified native backend algorithm and input type; unsupported
exact or approximate operations fail during compilation before preview reads. Population/internal-sample, window
and path/attribute preparation remain unavailable; use an Analysis observation.
All dependency Entities must share one datasource.

`PreviewResult.coverage.entity_rows` records actual Entity input counts;
`entity_row_limits` records their caps. These counts come from the bounded inputs
in the same query, not a full-source count. `rows_observed` counts result rows.
Reaching an input cap leaves `scope_exhaustion="unknown"`; a lower count proves
exhaustion of that scoped Entity input. Metric coverage remains `sample_only`.
`execution_limits` reports the backend, requested timeout and actual native timeout
support. No scan-row or scan-byte cap is requested by preview; these limits are
`None`, and physical scan statistics are unknown. Server-side policies can impose
additional limits. Native timeouts are not end-to-end deadlines; failures never
publish partial aggregates as successful preview results. The display limit is
independent from input acquisition and aggregate scope.

`catalog.validate(refs)` requires a nonempty unique sequence of named objects.
Empty, invalid and cross-project selections fail before acquiring a connection;
`None` does not request whole-project validation. Readiness alone retains
`refs=None` for its full offline loaded scope.

`catalog.validate(refs)` connects to the selected definitions' complete physical
dependency closure. For each selected Entity source it establishes the Entity
output from actual metadata, checks primary-key columns and field bindings, and
validates the declared fields' numeric/duration types and temporal parser/timezone
contracts. These checks use the transformed Entity and field output types, not
just the raw column names or datasource family. An already-aware timestamp
rejects an explicit parser timezone, including when both zones are equal;
ClickHouse native timestamps are aware even when Ibis omits the zone label.
Datasource defaults do not reinterpret aware sources. Native DATE and naive
timestamp fields require parser timezone or Datasource wall_clock_timezone,
including parse=None. Static encoded fields without this declaration are also
readiness blockers. DATE validity endpoints share one normalized source zone;
DATE snapshot and temporal-set endpoints must match their boundary declaration.
Preview displays actual physical kind and source declaration without consulting
the host report timezone.
Reports retain physical types, affected refs, declaration locations and repairs.
Fixed CHAR/CHARACTER columns on PostgreSQL, MySQL/MariaDB and Trino have logical
string types for schema validation while inspection retains physical widths.
They can supply categorical fields and Entity keys, but cannot satisfy numeric
Measure contracts. Backend padding and comparison semantics remain native.
Unknown/unavailable types cannot produce a successful validation result. Schema
checks expose `observed["unavailable_columns"]` as physical column names mapped to
raw types and `observed["unavailable_field_refs"]` as fields whose type checks could
not run. Direct Entities still validate fields independent of those columns;
unavailable columns are not reported as missing. Expression Entities require a
complete typed input to establish their transformed output and fail closed when
that input is unavailable. Repairs identify the unavailable columns and suggest
supported source types or explicit `md.table(columns=...)` projection.

A string identifier or category belongs in a Dimension. To count its distinct
values, use `dimension.count_distinct()` rather than binding it as a Measure;
Measure physical outputs must remain numeric or duration.

Without explicit data checks, validation forbids scope and reads no business
rows. Preview and analysis share the same physical field checks when binding
consumed inputs, before business-data execution. They recheck current source
types; a previous validation is not a permanent certificate. The check does not
qualify arbitrary analysis methods, inspect source values for parser compliance,
or promote readiness. Explicit `ms.source_check` rules for missingness, enum, uniqueness, freshness, relationship
matches or cardinality require a bounded scope when reading rows. Their builders
accept native loaded fields/relationships or their explicit `ms.ref` declaration
selectors. Anonymous arithmetic and routed or anchored fields are rejected. Relationship match `side` is `from` or `both`; cardinality is
`one_to_one`, `many_to_one`, `one_to_many` or `many_to_many` in the declared
from-Entity to to-Entity direction. Results report
that actual scope and remain ephemeral. Analysis trusts declared identity,
relationship cardinality and version grain without automatically running these
checks. Missing scalar matches follow the consuming operator's NULL policy;
explicit source_check is the route for validating source matching expectations.

PreviewResult.is_truncated reports whether retained preview rows omit observed
values. Acquisition coverage and retained-row truncation remain separate facts.
Preview does not establish business completeness or publish calendar authority.

## Errors and implementation

Semantic errors retain structured expected/received facts, declaration locations
and concrete repairs. Missing business definitions cannot be repaired by guessed
source names. For unavailable checks, `catalog.validate()` reports a redacted
backend diagnostic and classifies known causes such as permission denial,
unsupported operations, missing sources, connection failures, and timeouts.
If the diagnostic does not establish a cause, `observed.code` is `unknown`.
An Entity whose datasource declaration is absent produces `missing_datasource_ref`,
separate from a missing Entity reference. Preview scope and source-binding errors
and invalid validation checks or check/scope combinations use `invalid_parameter`
with a repair for the actual operation; backend execution failures remain
`materialize_failed`.

[loader.py](../../../marivo/semantic/loader.py) and
[reader.py](../../../marivo/semantic/reader.py) own project assembly. The
[Catalog façade](../../../marivo/semantic/catalog.py) serves public consumption and
delegates execution to [Catalog previews](../../../marivo/semantic/catalog_previews.py).
[readiness.py](../../../marivo/semantic/readiness.py) and
[runtime validation](../../../marivo/semantic/runtime_check/validation.py) own their
respective reports. [check.py](../../../marivo/semantic/check.py) exposes project
checking through the CLI without creating another semantic state authority.
