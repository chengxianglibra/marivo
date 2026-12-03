marivo.semantic
===============

.. currentmodule:: marivo.semantic

.. automodule:: marivo.semantic
   :no-members:

Project loading and imports
---------------------------

Each ``ms.load()`` returns an independent semantic snapshot. Model files and
relative imports use fresh synthetic namespaces without changing ``sys.path``;
modules remain until process exit, including after failure. Repeated loads of
unchanged definitions retain the same definition fingerprint. Import model
siblings with ``from .fields import amount``; use ``ms.ref.*`` for cross-domain
and external-root dependencies. Model absolute imports are unsupported.
Ordinary dependencies retain Python import caching. A Session captures its
Catalog once with synchronized first initialization; later loads do not update it.

Declaration decorators
----------------------

Declaration constructors have dedicated pages in a separate directory to avoid
case-insensitive filename collisions with catalog-object classes.

.. autosummary::
   :toctree: api/constructors/
   :nosignatures:
   :caption: Declaration constructors

   entity
   dimension
   measure
   metric
   relationship
   time_dimension
   domain

An explicit ``name`` declares an Entity directly; omitting it returns a
decorator whose function receives one Source Table and returns one derived
Ibis Table. The output schema owns identity, versioning and downstream fields.
Actual physical input types and capability qualification remain Source facts.
Snapshot and validity coordinates stay outside ``primary_key``.

Source time declarations
------------------------

``ms.date(timezone=...)`` declares a native DATE business timezone.
``ms.timestamp`` and both date-only and time-bearing ``ms.strptime`` formats
accept IANA names or fixed offsets. Omission uses Datasource
``wall_clock_timezone``; missing declarations reject before business-data reads.
``ms.hour_prefix`` inherits its prefix field's effective declaration. Aware
physical timestamps ignore the Datasource default and reject parser timezones.
DATE projections retain date labels; time membership assigns each whole row by
its business-day start, without reconstructing event totals in another zone.

Ordered ``ms.strptime`` formats (``%Y%m%d``, ``%Y-%m-%d`` and their fixed-width
hour/minute/second extensions) declare valid, zero-padded source encodings with
exact separators. Qualifying ranges compare the original physical column to
same-type constants in its source timezone; constants round up to the first
represented tick. No additional flag or source audit is required. Noncanonical
values violate this declaration. Other formats, derived inputs and unqualified
endpoints retain native parsing; output projections also retain native parsing.

ClickHouse 22.3 supports ordered formats using Date32/DateTime64 conversions.
Other formats require ClickHouse 23.3 or newer and fail capability checks before
business query submission on older servers.

``ms.validity`` has no timezone parameter: DATE bounds derive one common field
zone. ``ms.snapshot.timezone`` remains an explicit boundary declaration. Business
calendars, holidays and fiscal periods are ordinary business data maintained
outside Marivo; the harness supplies explicit observation ranges and mappings.


Typed expression authoring
--------------------------

Physical Entity/Field/Relationship constructors and ``ms.ref.*`` capture native
Ibis Deferred symbols with typed identity roles. Compose them directly; the
loader binds the complete dependency scope before publishing Catalog objects.
Measure and Metric decorators return numeric RowExpression and MetricExpression
carriers respectively. Both declarations take zero arguments. Supported forward
references bind without replaying imports or calling authored functions.
``time=field`` fixes one source reduction's contribution clock. If omitted,
the reduction inherits its single contribution Entity's optional
``default_time``, which can name a native TimeDimension through a typed
forward reference. Otherwise the reduction has no clock. Explicit
``time=None`` disables default-time inheritance and leaves the branch without
a contribution clock. Metric composition retains individual branch
clocks. ``EntityDefinition.default_time`` records the declared field and
``MetricDefinition.time_bindings`` records each branch's fixed binding and
provenance (``explicit`` or ``entity_default``) or the absence of a clock.
``ms.load()`` publishes declarations bound at module level in their owning
model files; aliases are collected once. Distinct declarations cannot share a
full identity, and Session-owned closures are not admitted for publication.
Published Measure identities include their contribution Entity:
``catalog.get("measure:sales.orders.margin")``. Metric identities are domain-qualified:
``catalog.get("metric:sales.revenue")``.

Read ``metric.definition.formula`` for concise, single-line display notation
and ``metric.definition.explanation`` for its generated English calculation
summary. Both are available in ``metric.to_dict()["definition"]`` and the
Catalog Metric detail response. These fields use the captured definition without
reading source data. Author-provided meaning is in
``metric.definition.context.business_definition``.

Semantic objects need not remain bound to their original definition versions;
a same-path definition change alone does not reject an input. The agent/user
accepts the consequences of semantic changes during analysis. Resolving consumers
use their completed scope; immutable expressions retain their stored computation
and facts without live refresh. Pure Measure additivity still checks coordinate
presence, kind, native time role and permission. Definition fingerprints and
cache keys describe actual consumed definitions; persisted provenance and records
retain their owning contracts.

Use ``marivo.help("semantic.expressions")`` for receiver operations and
``catalog.get("measure:sales.orders.amount").show()`` for captured
definition facts. Deferred itself has no Marivo contract or show method. Numeric
rows reduce through ``sum/mean/min/max/median/quantile/weighted_mean``; completed
Metrics combine through arithmetic and accept scope-checked ``where`` and
``per(...).reducer()``. Place membership rules directly in ``per`` samples or
``observe.by``; explicit external domains require complete output-key coverage,
while internal domains allow subsets. Division uses ``/``; zero denominators and
zero paired-weight sums return NA before arithmetic. Independent ``nulls``
policies remain operator-local strings; declaration-wide
empty/null/zero-denominator policies, old factories and default folds are
rejected with a concrete reauthoring action.

Named objects and stage roles
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

``get`` and ``search`` return the same eight named object kinds. ``SemanticObject``
is their closed type union. Objects expose canonical ``id`` and captured
``definition``/``provenance`` metadata; use them directly after narrowing ``kind``.
``get(id)`` accepts a canonical string, while reusing an existing object needs
no lookup. Named leaf references resolve in the receiving Catalog or Session's
completed scope after project and owner checks. Display remains bound to the
original captured definition.

``field.via(mv.path(...))`` captures a directed scalar route ending at the
field's Entity. Use ``relationship.at(anchor)`` for a step's target version
and ``source_at`` for the path's source version. A scalar field can also
specify the terminal version with ``field.at(anchor)``; use one declaration
per node.

``RowExpression`` has the closed roles ``dimension``, ``time``, ``numeric`` and
``boolean``; ``MetricExpression`` has ``numeric`` and ``boolean`` roles. Numeric
comparisons return the same stage's boolean role. Anonymous expressions have no
Catalog identity and require explicit output names. Measure and Metric decorators
keep their numeric stage return type even when they capture forward declarations;
Session consumption still requires closed inputs. These public types describe
returned values, rather than user construction or extension points.

All native TimeField sample reducers use represented samples without
scheduled-clock coverage checks or implicit zero/NULL completion, regardless of
``sample_interval``. Cadence never buckets timestamps or requires an observation
period. This policy is independent of formula shape and execution route; explicit
Population and calendar Grain domains, NULL and weight policies remain authoritative.
Both builtin calendar sample forms use the Session report timezone and
actual samples, even without a finite observation period. ``per(grain)`` uses
each branch's contribution time. ``per(field, grain=grain)`` fixes the sample
field. Grain-only sampling needs at least one clocked branch; independent
branches retain their scope at represented sample keys. Explicit fields supply
their sample domain. Windows require an observation endpoint.

``ms.rescale(expr, divisor=..., unit=...)`` explicitly divides a numeric Row or
completed Metric by a finite positive constant and declares its target unit.
The source unit must be known after binding; stage, source roots, time restrictions
and sum permissions are preserved. The author owns the factor and business meaning,
including cross-dimension assertions and ``divisor=1``. No conversion is inferred.
Ordinary scalar division retains the source unit, and a Measure unit assertion
remains compatible with a known inferred unit. Fixed duration factors do not
change with the analysis window. See ``marivo.help("semantic.rescale")``.

.. autosummary::
   :toctree: api/
   :nosignatures:

   additive_all
   additive_except
   additive_over
   non_additive
   rescale
   snapshot
   validity
   join_on

Column helpers
--------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   dimension_column
   measure_column
   time_dimension_column

Time parsing
------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   date
   timestamp
   strptime
   hour_prefix

Provenance
----------

.. autosummary::
   :toctree: api/
   :nosignatures:


Readiness & runtime checks
--------------------------

.. autosummary::
   :toctree: api/
   :nosignatures:


``catalog.validate(refs, checks=..., scope=...)`` independently checks
the selected physical dependency closure: current connectivity, Entity output
schemas, field bindings, numeric/duration types, and temporal parser/timezone contracts.
Preview and analysis reuse the same field checks. It also runs explicitly
declared data expectations. Construct expectations with ``source_check`` using
native loaded fields/relationships or explicit ``ms.ref`` declaration selectors.
Anonymous, routed and anchored expressions are rejected by these builders.
Relationship match ``side`` is
``"from"`` or ``"both"``; expected cardinality is ``"one_to_one"``,
``"many_to_one"``, ``"one_to_many"`` or ``"many_to_many"`` in the declared direction.
Metadata-only validation forbids ``scope`` and never queries user data; declared
data checks require an explicit bounded scope and never change readiness.

.. autodata:: source_check
   :annotation:

.. autodata:: SemanticObject
   :annotation:

Symbols, binding & loading
--------------------------

``ref`` is the exact-kind native lookup-symbol namespace. Use ``bind`` to
apply a native physical field to a direct Entity alias inside a restricted Ibis
Dimension/TimeDimension body. Loader binding checks kind, owner and time role.

Use ``dimension_column`` and ``measure_column`` with different semantic names
to declare grouping and quantity roles over the same numeric Entity output
column. For a shared derived value, create that column in the Entity body first.
``@measure`` composes established quantities; it does not convert a Dimension.
Dimension arithmetic and quantity reductions such as ``sum``/``mean`` require
the Measure role; existing Dimension counting reductions remain supported.
Measure/Metric bodies accept tuple and list literals as expression arguments;
captured lists become tuples.

Entity bodies accept typed scalar backend builtin UDFs declared with
``ibis.udf.scalar.builtin``, with at least one argument and concrete argument/return
types. Zero-argument builtin UDFs are not admitted. They capture the function identity and signature
without executing the Python function body. Backend support is checked during
execution; arbitrary Python helpers and Python/Pandas/Arrow UDFs are not admitted
as Entity body symbols.

Diagnostic identity fields retain their documented selectors. Use them only at
explicit declaration/check/physical boundaries; select analysis objects through the
canonical ``catalog.get("kind:path")`` after checking kind. Ordinary Analysis does not bind a symbol.
Equality builds a recipe rather than testing identity. Symbols are not supported
as boolean identities, hash keys, dictionary keys or container membership keys.
Invalid attributes and methods fail when a declaration or parameter captures the
recipe; ordinary Python attribute access, unused recipes and formatted strings
have no immediate-error guarantee.

.. autodata:: ref
   :annotation:

.. autosummary::
   :toctree: api/
   :nosignatures:

   bind
   load

Focused help
------------

``python -m marivo help`` only validates the active interpreter, package
version, and environment fingerprint. Use the sole public coordinator,
``marivo.help("semantic.<target>")``, for bounded constructor, catalog, and
validation contracts rendered from the semantic registry. The ``ms`` namespace
executes semantic operations and intentionally has no ``ms.help()`` alias.

The packaged semantic skill owns task exits, reuse and business authority,
evidence selection, and delivery. Help owns static usage and proof boundaries.
Catalog entries expose complete ``entry.definition`` and bounded ``entry.show()``.
Use type Help for static API navigation; query matching facts belong to result
pages. Inspecting a definition does not require readiness or preview.

Registered error instances retain concrete facts in Help even without a repair.
Aggregate load failures preserve child order and disclose omitted errors with
a full read through ``exc.errors``. Check cards display actual scope, affected
refs, and available repair routes; their display never repeats checks.

Typed field predicates retain their literal values and contribution root when
attached with ``Metric.where(...)``. The retained legacy materializer can raise
``filter_value_runtime_incompatible`` before query submission; this does not
qualify the new R2 execution route. Any required code/label mapping needs
confirmation from the business owner.

Captured definitions
--------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   CatalogScope
   CatalogFilters
   EntryProvenance
   DomainDefinition
   DatasourceDefinition
   EntityDefinition
   FieldDefinition
   MetricDefinition
   MetricContributionTimeRole
   MetricContributionClockBinding
   MetricNoContributionClockBinding
   RelationshipDefinition

Catalog & objects
-----------------

``catalog.search(query, kind=..., domain=..., entity=..., limit=10)`` returns
bounded ``CatalogPage`` candidates. Empty queries browse without models;
configured hybrid text search combines lexical and vector recall with RRF and
optional reranking. Search configuration is frozen at load. The optional
``semantic-search`` extra uses explicitly prepared revision-pinned local models;
embedding documents and reranking pairs reserve space for the object's business
definition and guardrails before packing qualifiers, direct dependencies and
other context. The tokenizer accounts for prefixes and special tokens. Required
input beyond the effective model budget raises a structured ``input_length``
error. Derived vector/index/ranking caches
live in ``<project_root>/.marivo/semantic/search/``. No business datasource is read.

``print(page)`` displays the default bounded current-page card, including the
declared datasource identity for each displayed Entity. ``repr(page)`` is a
single-line summary. Use ``page.show(max_output_bytes=None)`` to display all
current-page rows.

``catalog.get("metric:sales.revenue")`` returns one immutable object by canonical
identity. Narrow ``object.kind`` and consume the object directly in operations
allowed by its kind. Domain/Datasource do not acquire arithmetic.
``entry.related("dependencies")`` uses the complete loaded scope independently
from search filters; unloaded identities are separate ``outside_scope`` metadata.
Complete definitions and ``to_dict()/to_json()`` are independent of display
budgets. Query scores/snippets remain on pages. ``candidate_count`` is the
filtered total for browsing and the fixed candidate-pool count for text search.
Cursors bind the ordering across short-lived processes.
Changed scope, definitions, configuration or missing cached results rejects a
cursor and requires restarting the search.

``catalog.preview(...)``, ``catalog.preview_many(...)``,
``catalog.validate(...)``, and ``catalog.readiness(refs=[...])`` accept a
named semantic object selected from the same project. Anonymous expressions,
strings and bare declaration symbols are not accepted.
Readiness also accepts declared Measures and Metrics and expands their physical
dependencies. Requested and checked identities remain separate;
``analysis_ready_inputs`` contains only directly requested ready physical objects.
Consumers resolve named leaves by exact kind/path in their completed scope;
captured definition display and fixed Frame recovery retain their own snapshots.
Preview ``limit`` must be an integer
from 1 to 100 inclusive and bounds retained preview rows per result, independently
from the ``scope.max_rows`` acquisition guard. Invalid limits raise a structured
``SemanticRuntimeError`` before connection acquisition, with expected/received
input and a repair. Published Metrics support ordinary source reductions and arithmetic
previews on DuckDB, PostgreSQL, MySQL, Trino and ClickHouse through the shared nullable
Row/Metric kernel. Each Entity contributes at most ``min(scope.max_rows, 10_000)``
output rows. Population/sample/window and path/attribute-anchor preview preparation
is unavailable and fails before opening a source.
Derived Measures retain their existing preview restrictions; physical Measures
can be previewed as fields. Preview does not certify published expressions. One ``ms.load()`` is the
project-level static validation event for a
dependency-coherent authored slice; there is no separate per-object verify step.

For analysis-agent discovery, use ``marivo.help("analysis.inputs.catalog")``.
``catalog.search`` owns discovery, ``catalog.get`` owns canonical lookup,
named objects own captured meaning/navigation, and ``ms.ref.*`` owns authored
lookup symbols. Declare local business terms with
``ms.ai_context(aliases=["销售额", "Total Sales"])``. In lexical and hybrid
search, complete alias matches rank after exact IDs and paths, ahead of
ordinary relevance hits. Search includes all complete alias hits within the
filters regardless of candidate windows or relevance gates. An exact alias
hit shows the matched phrase in its first snippet. Read the full spelling
from the object's ``definition.context.aliases`` when the snippet is truncated.
Retrieve the chosen object by its canonical identity.

.. autosummary::
   :toctree: api/
   :nosignatures:

   SemanticCatalog
   CatalogPage
   Domain
   Datasource
   Entity
   Dimension
   TimeDimension
   Measure
   Metric
   Relationship
   RowExpression
   MetricExpression
   SemanticKind

Readiness & assessment
----------------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   ReadinessReport
   PreviewBatchResult
   ValidationReport

Keys & kinds
------------

.. autosummary::
   :toctree: api/
   :nosignatures:

   JoinKey

AI context
----------

.. autosummary::
   :toctree: api/
   :nosignatures:

   ai_context

Submodules
----------

.. list-table::
   :widths: 25 75
   :header-rows: 0

   * - ``marivo.semantic.errors``
     - Typed semantic errors and warnings raised across the semantic layer.
   * - ``marivo.semantic.typing``
     - Shared type aliases for the semantic surface.

Preview data display
--------------------

``PreviewResult.show(n=None, max_output_bytes=8192)`` fits complete returned
rows within a UTF-8 budget including the printed newline. ``render()`` accepts
the same controls and returns text without a newline. ``n=0`` shows metadata
and columns; ``max_output_bytes=None`` removes the byte limit, still respecting
``n``. Neither option reruns the preview or expands its source limit. The card's
``preview_limit`` and ``preview_rows_truncated`` describe retained preview rows;
``scope_coverage`` describes acquisition completeness. ``is_truncated=True`` can
accompany complete bounded acquisition when retained preview rows are bounded
independently. Scope coverage, sampling and warnings remain visible
independently of display omissions. ``PreviewBatchResult`` remains a batch summary.

Ordinary preview reuses datasource metadata-only physical scope preflight before
business reads; batches check all input scopes first. Captured partition evidence
requires complete partition values or a supported temporal range. Unavailable
partition values retain the explicit unpruned fallback; no partition is chosen
automatically. ``coverage.entity_rows`` and ``entity_row_limits`` report actual
Entity inputs and caps. A reached cap leaves exhaustion unknown; result-row
counts remain separate. ``execution_limits`` reports the requested native timeout
and actual support. No scan row/byte cap is requested, and physical scan statistics
are unknown. Entity aggregation and deduplication can scan beyond output limits.
Unordered input subsets are not representative samples or full-source estimates.

Returned authoring and report records
-------------------------------------

Construct context with ``ms.ai_context(...)``. Use ``ms.typing.AiContextValue`` for explicit
context annotations. Read readiness issue/input records through the report
fields and validation checks through ``ValidationReport.checks``. These returned
records retain their exact types and field Help without root constructor exports;
use ``marivo.help(type(value))`` for each owning type. Factory signatures document
the ten nominal symbol roles; runtime leaves remain native Deferred objects.
