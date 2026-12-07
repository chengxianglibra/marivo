# Populations and Source Observation

Analysis source construction captures explicit business definitions and domains.
It does not read source schemas/rows or create a Run. Source evaluation happens
through AnalysisFrame.persist (also the undisclosed compute and pending to_pandas). Preparation checks
bindings and qualifies operations before executing their aggregate queries. An
interval report may first read its output domain to check the selected interval
before qualifying or reading dependent Metrics. HTTP JSON source preparation
can also acquire rows to infer types. Fixed Frame operations consume saved data
without restoring those source definitions.

## Entry responsibilities

| Entry | Captured question | Output |
| --- | --- | --- |
| session.members(entity, at=..., where=...) | Source identities with exact membership/version scope | Population |
| mv.coordinates(by=..., keys=...) | Literal complete coordinates | Population |
| session.observe(metrics, by=..., where=...) | Named Metric evaluation on an explicit output domain | AnalysisFrame |
| session.read(population, fields, on=...) | Named scalar values on one eligible identity role, preserving all input keys | AnalysisFrame |
| session.frame(population) | Complete keys of a general Population | AnalysisFrame, possibly with no values |
| session.values(by=..., columns=..., rows=...) | Literal keys and named values under the Session owner | AnalysisFrame |
| frame.attribute(by=...) | Fresh contributions for retained source targets and fixed parent keys | AnalysisFrame |
| session.population_from(frame, on=...) | Explicit selected ordinary-key projection into a new semantic binding | Population |

Use typed Entity/field/Metric objects selected from the Catalog directly.
Native lookup symbols require loader binding before analysis. Frame objects, artifact IDs, pandas tables and
RawSqlResult are not source Metric operands. Session is the context for Catalog,
execution owner, Store and frozen default timezone. Source-free descriptions and
compositions at mv inherit their input owner when needed; cross-Session inputs fail. Same-project
named leaves bind by exact kind/path in the receiving Session's completed scope;
anonymous arithmetic remains fixed. Objects and derived Grouping/Population/checks
retain their project constraints, including literal coordinates and pure axes.
Cross-project inputs fail before source access. Captured Frames retain their
bound graphs after a later load.

Natural calendar inputs use explicit scopes and mv.grain(...). Some checks run during compute or persist.

## Population identity and set semantics

Population represents finite complete coordinate tuples, with explicit source or
Frame dependencies. A zero-axis domain can be empty or the singleton {()}; it
is not automatically one business member. A Field Null is a valid category.
An Entity identity contains every ordered non-null primary-key component.
A plain customer_id Dimension does not become a Customer identity.

members returns source-represented identities. Versioned Entities require their
exact instant anchor; the observation's later period cannot supply membership
time implicitly. Direct identity axes are compatible across selections at
different instants. Literal identity coordinates declare requested keys. A routed
identity from `mv.identity(path)` represents a distinct business role. See [versioning](../semantic/semantic-object-model.md#versioning-snapshot-and-validity).

Source analysis trusts declared identity, relationship cardinality and version
grain. Physical identity columns may be nullable in source metadata: semantic
`primary_key` supplies the complete, non-null identity assumption for ordinary
observations, shared aggregates and original Metric evaluation as well as Attribute.
Nullable metadata alone does not disqualify an otherwise qualified source binding.
Analysis adds no full-source NULL or uniqueness precheck; declaration violations
are not guaranteed to raise an error in ordinary members, read, classify,
aggregation or Top paths. Complete identities in the resolved relation and
declared to-one traversals can establish logical unique keys without scanning
the source to re-prove those declarations. Versioned relations require the
selected version or the complete retained version grain; membership expansion
does not automatically retain the root identity key.
Scalar reads join directly without rechecking uniqueness or requiring a
matching record. Within one prepared source relation, scalar paths reuse identical
relationship prefixes and their already projected columns, including when one
path continues or forks beyond another. Relationship identity and the selected
fixed or row-dependent version condition distinguish bindings. Read ordering
does not change the shared matches. Missing scalar matches produce NULL even
when the target field supplies a default for a matched row's NULL value.
Read and classify retain complete input keys and represent missing scalar
attributes as NULL. Classification of a new identity role requires every input
tuple to supply the complete target identity. Relationship traversal uses its
actual joins and set semantics when a source record is absent. Invalid declared
uniqueness can multiply contributions; analysis does not repair it by choosing an
arbitrary row. Use explicit source_check for source data-quality expectations.
Actual identity outputs must still be non-null complete keys. Their logical
uniqueness may follow from declarations or controlled operators; it does not
promise repeated duplicate detection. An unjoined table identity projection can
discharge its NULL check from physical metadata that proves every key part
non-null. Literal Session.values ingress and unknown relations still validate
their requested complete keys. Required type,
captured NULL/domain, operation-specific coverage and stored-output integrity
checks remain. Their numeric requirements follow the owning
[arithmetic and method contracts](operators-and-frames.md#null-empty-and-arithmetic-policies),
rather than a separate declaration-audit policy.

`classify(by=..., on=...)` appends single-valued fields and complete identity
roles. Existing compatible axes are reused and the receiver's complete tuples
are retained. An empty `by` leaves the domain as is. `session.read(P, fields, on=...)`
uses the same scalar lookup rules for named values and retains all of P's axes.
Omit `on` when the requested fields or roles have exactly one eligible identity
axis. If several axes qualify, pass the intended existing identity Grouping.
Reusing only existing coordinates needs no identity subject. State required version times on the field or Path used by the lookup.

`project(by=...)` selects and reorders existing axes, deduplicating complete
projected tuples. `identities(on=...)` selects one existing complete identity
axis and returns its distinct keys on the direct Entity axis. `mv.product`
combines disjoint Population and calendar/interval factors. Union, intersection,
and difference align compatible bound axes and retain left-side order.
`Population.where` evaluates row predicates against existing coordinate values.
Classify a missing field before filtering on it. Membership leaves compare
complete null-safe keys; field conditions select only when the result is True.
See [Semantic expressions](../semantic/expressions.md#predicates-and-scalar-paths).

`image(via=path, on=...)` returns distinct direct target identities. Complete
foreign keys retain target identities even if the target row is absent.
`preimage(targets, via=path, on=...)` retains every receiver tuple that can
reach at least one selected direct target identity, preserving all receiver
axes. A new image can include additional reachable targets. Build the directed
route with `mv.path(*steps, source_at=...)`; select a step's target version with
`relationship.at(anchor)`. A terminal version anchor is meaningful when the
consumer reads that target row. To test target existence at a particular
instant, build an explicit `session.members(Target, at=...)` domain and use
intersection or preimage.

Population preparation carries complete key groups and proven candidate keys
on the data relation. Projections that retain a complete candidate key need no
key deduplication. A qualified preimage can filter by existence instead of
returning each matching path witness. Its result retains all receiver axes.
Validation retains its original input scope separately from the selected data.
A qualified same-source consumer can apply a predicate Population at the source
and return only the aggregate and bounded diagnostics, including when the
selected data is empty. A Population used as an output or sample domain still
supplies its complete keys to that consumer.

## Observation domain, contributions and counts

Use one fieldless report TimeScope in `where` for range-only totals, or put one
CalendarAxis from `scope.by(grain)` in the `by` tuple for time grouping. Each contributing branch uses its own fixed contribution clock,
which may come from its Entity default. Report TimeScope and CalendarAxis affect only clocked branches. Independent branches
retain their own conditions, reduce by applicable ordinary keys, then broadcast
along missing report time coordinates. Different clocks share calendar coordinates,
without establishing the same business-object cohort.

| Report TimeScope in where | CalendarAxis in by | Observation |
| --- | --- | --- |
| Omitted | Omitted | Overall or ordinary classification, with no additional time constraint |
| Present | Omitted | Range-selected overall or classification, with no extra output axis |
| Omitted | Present | Finite selected time domain with ordinary output completion |
| Present | Present | Rejected, including identical selections |

Business calendar keys use ordinary fields. The harness supplies explicit ranges and comparison mappings.

Use `where=(scope, condition)` to conjoin a TimeScope and source conditions.
The comma forms a tuple whose terms are ANDed by observe. TimeScope is not a
predicate; `scope & condition`, `condition & scope` and their `|` variants reject
when constructing the expression.
An explicit field comparison is a RowPredicate on a fixed source field. It can
constrain a reduction without a clock and remains fixed throughout window evaluation.
Window endpoints come from the report interval or selected report buckets.

observe accepts one named Metric object, a nonempty list or tuple of them, or a
nonempty ordered Mapping of explicit names to closed Metric expressions. Only
a published root Metric object supplies a shorthand local name; added
expressions and direct source reducers/counts require Mapping. Duplicate or
invalid names reject at capture; list/tuple/Mapping order fixes output order. Names
do not establish Metric identity or business comparability. The
[Frame naming contract](analysis-frame.md#名称与-presence) owns these rules.
`by=()` requests a zero-axis cell. A tuple accepts Dimensions, non-time
Grouping rules and one optional CalendarAxis, in output axis order. Direct
TimeScopes, bare Grains and raw TimeExpressions are invalid in that tuple.
A single axis uses `by=(axis,)`, not `by=axis`. `by=P` selects exactly the
complete keys of a Population, including those without facts. A Population may
carry a single fieldless report time coordinate constructed with `mv.product`.
That coordinate supplies its own report bounds and cannot be combined with
another report time selector. `Population.axes` carries coordinate rules
without the selected keys, allocation or a new Session owner. Lists and Mapping
entries are frozen at capture.

Conflicting report time selectors reject at capture with bounded input facts and
the exact observe Help target, without expanding Population calendar cells.

Ordinary tuple time grouping returns the union of actual complete contribution
keys; it does not complete a calendar/category Cartesian product. A coordinate
exists before reducers ignore NULL or evaluate formulas: actual zero and all-NULL
contributions still support rows. Independent branches only broadcast over already
established full keys, including their ordinary classifications. An observation containing
only independent branches needs explicit by=Population for time grouping, unless a
Population count already carries compatible report time coordinates. This is checked
at capture without scanning facts; a clocked formula with no matching facts is a
valid typed zero-row result.

Multiple Metrics and formula leaves share the union of their supported coordinates.
At an existing coordinate, an absent sum/count branch is zero and an absent mean is
NA before formula evaluation. Adding a Metric can therefore add rows to another
Metric and change current-row statistics. Multiplication by zero does not remove
a declared branch's coordinate support. Separately observed Frames instead retain
missing-side NA/presence when aligned. Explicit output Populations retain exactly
their keys and existing contribution coverage checks; they do not filter facts.

Window branches support an endpoint when its actual window contribution set is
nonempty, including historical contributions without current-bucket facts. Historical
categories support only those endpoints with contributions. Empty windows do not
invent rows; use explicit by=Population for complete endpoints. Real zero/all-NULL
window contributions still support rows. all_history can naturally support every
selected endpoint. Each final time key needs a defined endpoint on every window
branch; an extra ordinary key without one rejects rather than receiving zero or NA.
Internal sample selection does not erase already established external support.
The complete calendar directory remains available independently of result rows;
empty selected axes never become zero-axis totals. Zero-axis sums/counts retain
their one-row empty result.

Native calendar merging requires consistent bucket boundaries, progress and
direct shift relations. A saved shift map must cover every origin bucket with
one unique target or a legal absence, and its targets must cover the entire
final baseline directory. Extra observed target keys without mappings reject
before completion/publication. A current result with extra keys can complete
independently, but automatic compare requires its directory to equal the saved
immediate origin. No facts, a legal absent target, and an unknown mapping retain
their distinct zero/absence/error contracts.

Within one observation, compatible ordinary native reductions share a grouped
SQL aggregate, including counts, exact/approximate quantiles and distinct counts,
weighted means, different root fields and matching calendar buckets. Each reducer
retains its admitted backend algorithm and parameters; multiple quantiles share
the aggregate input without combining their internal approximation states.
Compatibility includes the actual source, relationship and version reads,
time role, contribution range, predicates, memberships, output
keys and NULL policy. Logical occurrences retain independent values, types and
checks. Sampling, windows, Duration and dependent input boundaries keep their
own execution routes. Frequency distributions and other specialized state payloads
retain their execution programs; they are not ordinary scalar aggregate values.
Later native terminal composition may put independent aggregate blocks into
one statement; statement count alone does not prove scan
sharing. See [optimizer coverage](algebra-theory.md#实现编号与理论定律的对应).

A member without fact contributions has sum zero and count zero; a member with
facts whose values are all NULL has sum NULL and a positive contribution count.
Use a contribution count, not count(value) or the completed Frame row count,
to distinguish them. Mean/min/max remain NULL without valid samples. Empty
Population output has no rows. Source execution failures remain errors. Missing
scalar matches follow the NULL policy above. In per(P).mean(), zero-valued no-fact members participate; unknown
member values are skipped unless strict sample NULL checks are requested. Thus
an ignore-NULL mean is not a complete-Population mean when any member is unknown.

where constrains fact contributions; it is independent from by's output keys.
A selected output domain does not silently filter or renormalize contributions;
consumed contribution keys must satisfy the external domain's coverage contract.
Use where=mv.in_population(P) explicitly when the question restricts facts to P.
Internal explicit sample domains can instead select their own subset.

In source predicates, a Population with calendar buckets or interval values
matches time on each source leaf's own contribution clock, jointly with all
ordinary coordinates. Intervals use exact half-open bounds. Overlapping interval
values can each match a contribution and yield one membership decision.
A source leaf without a contribution clock rejects a time membership predicate.
`Population.where` compares existing time coordinate values as keys.
An observation with an interval Population axis accepts at most one represented
report interval. When the interval depends on source or Frame keys, evaluation
completes the output domain and its checks before reading dependent Metrics.
An empty domain yields an empty report when its dependent Metrics qualify.
Interval endpoints are coordinate values and can participate in Population set
operations.

P.count() captures its complete distinct tuples as a lazy integer Metric. It
includes Null categories and explicit identities without source records. Empty
P counts zero; the zero-axis unit domain counts one. P and Q count independently.
Grouping matches only coordinates already in P: to count identities by a new
attribute, classify to append the attribute first. Projecting identity away
counts distinct resulting categories. Fact conditions/windows do not reselect a
captured count denominator; ineffective count-only conditions/windows reject.
A fixed Population count is report independent. It broadcasts along a missing report
time axis, or matches existing compatible time coordinates already in P. Report
ranges and windows do not reselect its members. Its complete domain remains fixed under row predicates.

Qualified same-source counts on DuckDB, PostgreSQL, MySQL, Trino and ClickHouse
count distinct complete Population tuples in the source, carrying required
check summaries instead of downloading unused identity domains. Companion
Metrics can retain independent bounded reads. Calendars and internal-sample
domains keep their separate qualifications. When the necessary contribution
keys and output Population are source-representable, a NULL-safe anti-join
checks complete-tuple coverage before cropping and returns bounded failure
coordinates. Fixed and cross-source domains retain local coverage checks and
are not implicitly uploaded.

See [temporal semantics](../temporal-semantics.md) for exact intervals, nominal
buckets and contribution windows.

## Contribution occurrences and internal samples

Independent fact roots reduce independently under their own filters and time
roles, then combine on complete target keys. One root's facts cannot be multiplied
by another root's rows. Existence selection, overlapping membership allocation
and modeled association events retain different contribution meanings.

Place a membership descriptor directly in `observe.by` or `Metric.per` inputs.
It expands its ordered fields while retaining one complete correlated allocation
rule. For a rule containing `(tag, channel)`, `(rule, customer, channel)` gives
`(tag, customer, channel)`: a non-first field supplies its explicit position.
The first field cannot appear separately. Two rules R=(a,b), S=(c,d) in
`(R, S, b, d)` preserve `(a,c,b,d)`. Repeated coordinates, overlapping rules and
member fields in the wrong relative order reject; matching uses full coordinate
identity, including paths and time roles.

Pass membership rules directly in a grouping tuple. Pass `by=P` to observe
the complete Population as a single input. Population stores no allocation rules;
`population.axes` reuses only coordinate definitions. Internal samples retain
their own allocation shape.
Outer and inner rules are independent. Separate descriptors form independent
factors. Repeated `(contribution identity, bucket)` pairs are set occurrences;
equal-valued distinct contributions remain separate. unmatched is explicit
exclude or Null. Membership repeats the full contribution in each distinct
bucket without renormalizing after selection. An unversioned same-root rule with
no path takes its bucket directly from the contribution row. A matched row with
a NULL field still supplies a NULL bucket.

External P must cover all necessary complete output keys after explicit fact
conditions, time constraints and unmatched handling, before internal sampling or
output cropping. Check complete tuples with Null-safe identity equality, rather
than each axis projection. Missing keys raise a typed coverage error with bounded
examples; enlarge P or explicitly restrict fact contributions. An existence
condition `in_population(P)` can retain a fact that also allocates to other buckets,
so it does not guarantee coverage. Extra keys in P retain the Metric's empty-input
value. Empty P is legal only when the necessary key set is empty; a necessary
zero-axis `()` key requires the singleton domain. Multi-root necessary keys union
across roots. Internal sample selection, empty samples, Top-0 and later operations
cannot hide required coverage failures. Completed historical Frames consume fixed
data without rechecking their original sources.
Ordinary reductions on the same exact bound support can share one source
coverage witness. The source binding, effective period, predicates, and complete
coordinate layout govern support identity.

`Metric.per(samples)` completes the entire child Metric within each external and
internal key pair before applying the sample reducer. An average of per-customer
ratios is not an overall ratio. Implicit field samples retain observed joint
external/internal keys: completing output calendar buckets does not cross every
bucket with every sample in the observation window. TimeField samples allow
missing clocks even when sample_interval declares a cadence.
A complete explicit internal Population selects full sample tuples for each
external and enclosing sample key. Every shared axis requires equality of all
its ordered components. Axes share a semantic role, relationship path, and
compatible version or time binding. Nullable field categories compare with
NULL-safe equality. Interval samples match their exact half-open bounds across
directories. Overlapping intervals each receive eligible contributions. A
finite interval selection supplies its own clock boundaries and keeps its
original directory keys. This applies when the interval selection is combined
with independent Population factors or projected to a new axis order.
Sample axes without a shared binding retain all values
present in each selected tuple. When no axes are shared, each parent key uses
the whole Population. Compatible samples without facts use the child's
empty-input policy, while a parent with no compatible samples has an empty fold.
Use a membership directly, an ordered nonempty tuple, P, or `(P, rule, ...)`.
Each nested layer selects and completes samples against the output and all
enclosing sample keys. External coordinates survive an empty fold. A strict
sample reducer checks the values of its selected samples.

Builtin calendar folds use actual sample keys in the Session's report timezone.
`Metric.per(grain)` follows each branch's contribution time, while
`Metric.per(field, grain=grain)` uses the named native sample field. Both preserve
the full external, parent and sample tuple until the entire child Metric has
completed. Internal samples never inherit an output calendar's candidate grid.

## Fixed-data bridge to a new source question

session.population_from(frame, on=...) projects complete ordinary axes, deduplicates
joint tuples, and binds them to caller-supplied resolved Field/Entity targets.
on is required, including legal on=(). The axis belongs to that exact Frame;
target Catalog, role, complete key type, unit and time constraints still apply.
The caller declares business correspondence: compatible key shapes do not prove
original semantic identity. Ordinary fields cannot be promoted into Entity identity.
Interval/calendar/paired axes and arbitrary value columns are not bridge inputs.
An unanchored versioned field can carry an existing unanchored ordinary axis for
the same direct field. For a new versioned field binding, specify the target's
version with `field.at(session.instant(...))`. An existing fixed or row-time axis
retains its captured time facts.

The bridge is lazy. It completes input checks and selection before a new source
consumer reads its keys. A completed input fixes those keys; a pending selection
can rerun when evaluated. Empty input remains an empty constraint. Multiple
selected axes remain correlated, rather than becoming a product of projections.

```python
regional = session.observe({"revenue": revenue}, where=period, by=(region,))
chosen = regional.top(5, by=regional["revenue"]).persist()
parents = session.population_from(chosen, on=((chosen.axes[0], region),))
cities = session.observe(
    {"revenue": revenue},
    by=(region, city),
    where=(period, mv.in_population(parents)),
).persist()
```

Here period, revenue, region and city are explicit same-Session/semantic inputs.
The new question preserves chosen region keys but reads city/revenue again.
It does not recover the historical city selection or promise a cross-read snapshot.

## Captured source contribution targets

Frame.attribute(by=...) consumes the receiver's direct Metric or admitted comparison
outputs. Each target retains its own captured source state, scope and correspondence.
Direct select/rename preserves target identity. Ordinary Column arithmetic cannot
become a source Metric; combine ratios or fixed linear formulas before observe.
The restricted align endpoint difference is an explicit admitted exception.

The current complete receiver rows fix the parent key domain and observed totals.
Attribute first completes any pending selection. Exact decomposition independently
reads parent and fine inputs; replacement games capture both endpoint group states
and derive their totals from those fixed states. Reads need not share a snapshot,
source version or raw identity set. The parent formula uses its original scope before the new classification;
fine inputs add that classification. Original predicates,
Population allocation, window dependencies, strict formulas and numeric checks stay
attached. A fixed parent selection is never reranked against the new source values.
Interval, calendar and paired coordinates preserve each endpoint's exact scope and
original complete frozen correspondence. They are not reduced away or rematched
from the selected subset.

by is a nonempty tuple of new business classifications, including explicit membership
Grouping rules, or one complete Population. The latter preserves correlated full
fine keys, allocation and valid no-fact candidates; tuple axes request actual groups.
Each target binds new named classifications in its own retained source scope,
including both ends of a comparison; missing dependencies identify the affected
side. The original Metric graph is preserved. Cross-project classifications and
foreign Session owners fail before source reads.
Neither variant introduces arbitrary new time refinement. All targets must have
admitted rules and coverage; one unsupported target rejects the whole request.

The qualified contribution route uses physical tables through the existing native
DuckDB, PostgreSQL, MySQL, Trino and ClickHouse source execution paths, subject to
the backend's actual method, type, key and source restrictions. Attribute trusts
semantic identity, relationship cardinality and version-grain declarations. It does
not scan for duplicate source keys or re-prove ordinary scalar classification.
Parent aggregates use the original scope; fine aggregates use the classified scope,
without a per-identity coverage self-join. Explicit source_check remains the route
for declared data-quality expectations.
Operation-specific membership/Population coverage and overlap, distinct values
crossing groups, complete time correspondence and necessary numeric checks remain.
Data-dependent partition checks run in the same backend statement: successful reads
return aggregates; failures retain one deterministic key per check and at most six
conflicting groups. Only failed candidates are sorted; no evidence reread occurs.
Python consumes aggregate keys, components and bounded diagnostics. Final closure
neither replaces these operation checks nor proves consistency between reads.
The existing rejection of incompatible non-temporal scopes within one root remains;
such scopes are never merged merely because their root matches.
Remote Attribute original-input admission requires direct physical integer,
string or date32 identities and backend-qualified string carriers. MySQL/MariaDB
observation predicates and their Attribute replays compare strings using the
source column's collation. Attribute grouping and membership also use that
collation, including the database default. Completed Frame keys and cross-endpoint alignment compare the actual
returned values, so different representative strings remain different keys even
when the source collation considers them equal. Other backends retain their
existing string qualification. Physical identity columns may
be nullable in source metadata: the semantic `primary_key` declaration supplies
the complete, non-null identity assumption. Attribute adds no full-source NULL or
uniqueness precheck. Violating that declaration is not guaranteed to raise an
error; use explicit `source_check` when source-data verification is required.
Existing identity-output integrity and operation-specific checks remain required.
ClickHouse Enum8/Enum16 (including Nullable wrappers) are decoded string inputs
for Attribute equality, grouping and filters. This does not qualify their numeric
native order as string order for Query Top, which sorts decoded strings.
Attribute excludes FixedString; Query preserves NUL padding in decoded strings. ClickHouse MergeTree and Distributed inputs support native joins. Distributed
statements compile IN subqueries and joins as GLOBAL IN/JOIN: the initiator
computes complete subquery inputs and broadcasts them to shards, preserving
cross-shard membership and join semantics. There is no shard-count restriction.
The declared Distributed source and all target View filters remain effective;
Marivo does not rewrite distributed_product_mode or substitute remote target tables.
Physical engine metadata must remain visible through system.tables.
Relative attribution rejects a zero fresh baseline with its target and first
failing parent coordinate; inspect the baseline window and source retention/filter
conditions, or select absolute change.
Additive, direct ratio, native mean/weighted mean and captured fixed linear/window
rules retain their owning numeric semantics. Fixed division and Metric rescale
retain the original typed divisor and division order, including native Float64
division boundaries (operand conversion precedes division); rescale also retains
its declared target unit. Pending
ratio components disclose their own numerator and denominator units before reads.
Output carries contribution, total,
observed_total and contribution_share per target plus original fine diagnostics,
components and presence. Zero defined totals retain signed contributions and give
NA shares. Filtering the report preserves original totals and method facts.

Rules bind per target before business reads. Additive, native mean/weighted mean,
component ratios and captured fixed linear formulas retain their original total
contributions. A paired target outside the exact rules may bind a qualified
whole-Metric group-replacement Shapley game. There is no public method selector
or player-count threshold, and failed exact checks never switch to a game.

Paired rate/mix rules add `effect.within`, `effect.mix` and `effect.entry_exit` for
each target. For a group supported at both endpoints, let r be its numerator divided
by its denominator and w its share of the parent denominator. The symmetric effects
are `within=(w0+w1)/2*(r1-r0)` and `mix=(r0+r1)/2*(w1-w0)`. Their sum is the original
change in the group's parent-normalized numerator. An entering or exiting supported
group has zero within/mix and its entire contribution in entry_exit; a zero-support
side must have zero numerator mass. Undefined original group rates remain NA.
Fixed linear wrappers preserve ordered arithmetic and each ratio's own denominator;
formulas mixing additive and rate terms also expose `effect.additive`. Level and
pure additive targets do not manufacture rate/mix effects. Relative contributions
and effects divide by the same absolute fresh parent baseline, which must be defined
and nonzero. Effects sum to each group's contribution.

Rate/mix requires positive parent denominators, nonnegative group denominators and
nonnegative actual effective pair weights. It validates each captured component and
support count between independent parent and summed fine inputs, validates original
positive-support group values against N/D, and checks effect and final closure.
Negative pair weights cannot be hidden by a positive group weight sum. Checks use
only the same relevant source reads; they do not re-prove semantic identity or reread
inconsistent inputs. Violations fail the complete request without switching rules,
changing weights, rebalancing contributions or publishing a partial result.

`attribute_components/v1` checks exact integral masses. Float64 uses stable summation
with a budget of `16*(terms+1)*ulp(magnitude)`, where magnitude is the greater of the
expected magnitude and the sum of absolute terms. Typed Decimal and Duration
identities include their finishing quantum only where rounding applies. Float64
effect identities additionally propagate rounding from their actual endpoint
rates, weights and allocation operands through the ordered arithmetic and fixed
linear wrappers. Those invocation-only bounds do not relax source component
consistency checks and are never persisted as executable state. Unrepresentable
or nonfinite budgets fail through the numeric owner with the captured target and
parent/fine witness. Paired
rate/mix final closure uses `attribute_rate_mix/v1`, without the previous 1% business
allowance. Unchanged additive/level paths retain `attribute_closure/v2`: exact
integer/count and final Duration ticks, the common final Decimal scale's
`(n+1)/2` quantum window, and Float64's greater of 1% of the absolute fresh requested
final total and its numeric rounding budget. Zero totals retain only that numeric
budget. All totals, residuals and budgets must be finite. Historical observed totals
remain separate; passing closure does not certify a cross-source snapshot. Inert
cold facts preserve their original versioned explanation without rerunning checks.

### Shapley replacement games

`attribute(by=..., permutations=1024, seed=0)` validates both sampling inputs before
reads: permutations is an integer at least two and seed a nonnegative integer;
both exclude bool. Exact targets retain their existing rules without synthetic SE.
Paired nonlinear targets bind the complete original Metric, with the same formula,
constants, reducer roles, q, units and NULL policy at both endpoints. Definition
versions alone are not formula identity. Level keeps its existing share admission.

One complete joint fine key is a player. The directory is the endpoint union,
including NULL classification keys. Parent selection, player directory, endpoint
scopes and captured definitions remain fixed for the call. Current games require
single-valued classification tuples and qualified physical sources; Population
and membership game routes retain their existing qualification boundaries.

State is an optimization, rather than a prerequisite for Shapley. Qualified masses, counts, weighted components and extrema reuse typed states.
Qualified exact quantiles use typed value-frequency buckets and an incremental
rank index only when the original native finisher is proven equivalent: PostgreSQL
non-Decimal inputs, and DuckDB non-Decimal q=0/1. Other admitted quantiles retain
native coalition queries. Exact numeric distinct uses qualified membership. Actual input identity, scope,
masks and dependencies govern sharing; names or equal fingerprints alone do not.
Different q values can share a distribution while retaining separate finishers.
No-fact sum zero remains distinct from a present all-NULL sum. State games retain
the conservative finite interval/demand proof over all replacement combinations.

Float SUM and native AVG use summary reconstruction: merge captured group sums
with local Python sum() in fixed player order, and merge same-valid-mask SUM/count
for mean. This uses Python's floating summation algorithm, rather than promising
a sequential binary64 left fold. Floating
weighted SUM components retain co-valid masks. Declared result carriers, NULL,
empty-support and overflow rules remain enforced. These games explain the
state-reconstructed Metric; accumulation and AVG finishing can differ from native
whole-input aggregation. Facts mark `summary_reconstruction/v1`, with no bias
bound. Nonlinear formulas can amplify small summary differences. Cached endpoints
and `total` use the reconstruction; `observed_total` preserves historical values.

When no state route is qualified, native queries execute the original reducer over
coalition-selected current and baseline rows on the original backend. Native
quantile interpolation and approximate quantiles retain their ordinary algorithms;
no alternate quantile algorithm or second execution engine is introduced. Each paired leaf must have compatible captured
native source owners and types; leaves from different source roots retain their
own native owners. Original field recipes, masks, filters, time and parent mapping
remain attached. Unsupported ordinary algorithms or input shapes remain errors. Native aggregate
admission precedes frequency capture; state never supplies an otherwise unsupported
source algorithm. MySQL/Trino exact quantiles and ClickHouse Decimal exact quantiles
therefore reject before business reads.

Explicit `approx_nunique` uses native approximate distinct in DuckDB, Trino and
ClickHouse. It never sums per-group estimates, merges unqualified sketches, or
substitutes exact distinct. PostgreSQL/MySQL reject this operation. Native method
facts retain the original reducer and `native_approximate_metric/v1`.

Native queries are independent reads. No consistent snapshot, temporary table,
raw-input materialization, additional drift scan or source identity audit is
required. Rows may change between queries. The fixed player directory defines the
analysis domain; later reads do not refresh it or the semantic definitions. Only
actually visited native coalition values are validated; this does not certify
unvisited combinations or future source data. Any failed required query/value
rejects the whole call, without retry, skipped coalition or partial publication.

A versioned deterministic stream over typed parent/player keys and seed generates
complete permutations. The target name and physical source return order do not
select the stream. Each coalition is evaluated once and cached, with one shared
empty/full endpoint value. Original leaf values finish before the whole formula;
typed marginal subtraction precedes Float64 conversion. Every sampled path closes
to the cached full-minus-empty difference. Conversion/summation budgets enforce
closure without a 1% allowance or residual allocation. Relative contributions and
SE divide by one defined nonzero absolute cached baseline. Historical
`observed_total` and per-group diagnostics remain separate from these endpoints.

State `contribution_std_error` estimates permutation sampling error conditional on
captured summaries; it does not estimate summary reconstruction bias. With independent
native queries it is the sample statistic of the observed cached marginals; it
cannot isolate permutation error from input changes, quantify source drift, or
supply a confidence bound for it. Native approximate metrics additionally retain
their own algorithm variation; no new approximation-error guarantee is inferred.

For n>=1 players, unique coalition values are bounded by
`min(2**n, 2 + permutations*(n-1))`. State capture reads do not grow with M/U;
exact frequency transfer is O(D), worst O(N). Native query counts may grow with U,
and scanning work may approach O(U*N); parameters, results and actual submitted
statements are recorded independently of logical coalition counts. A query may
serve compatible targets, or one coalition may need several source reads. Returned
rows and decoded Arrow/state bytes are not scanned rows, wire bytes or peak memory.
Unknown backend statistics remain unknown. Physical scan claims need independent
plan/profile evidence. Persisted facts distinguish the execution policies and
costs, without storing distributions, source connections or executable formulas.

Compute retains each target's original observation. Persist stores supported
observations, their comparison endpoints, predicates and frozen Frame-backed
Population inputs. Explicit attribution on a reopened Frame binds these under
the Session's pinned semantic version. Current rows and fixed coordinates
define the selected parent domain, while evaluation reads fresh values.
For an unqualified state route or missing observations, continue ordinary
investigation explicitly: population_from on governed ordinary parent axes,
in_population to restrict facts, then observe and compare/align. A multi-time parent
requires its complete period-specific joint keys, not a global region projection.
[Result metadata and method facts](result-and-method-facts.md) owns cold explanatory reads.

## Implementation map

[population.py](../../../marivo/analysis/dsl/population.py) owns domain composition;
[frame_population.py](../../../marivo/analysis/dsl/frame_population.py) owns bridges.
[binding/observe.py](../../../marivo/analysis/binding/observe.py) and
[binding/membership.py](../../../marivo/analysis/binding/membership.py) own source
bindings and internal sample admission. The calendar sample binder checks the
relationship between internal and parent time grids. [Calendar sample binding](../../../marivo/analysis/binding/calendar_samples.py)

The DSL captures Attribute endpoints and projects their
parent domains. [Endpoint binding](../../../marivo/analysis/dsl/frame_attribute_binding.py) ·
[Parent domain projection](../../../marivo/analysis/dsl/frame_attribute_projection.py)

The binding layer validates contribution rules. [Attribute rules](../../../marivo/analysis/binding/attribute_rules.py)

[compiler/populations.py](../../../marivo/analysis/compiler/populations.py)
and [compiler/observation.py](../../../marivo/analysis/compiler/observation.py)
compile their explicit dependencies into the shared schedule.

### Fixed parent coordinates

`AnalysisFrame.fix` retains each removed source axis as a typed complete fixed key in its
attribution binding. Attribute combines the remaining selected parent keys
with a singleton domain over the fixed original axes. This condition retains exact
axis paths and membership allocation authority; it does not reconstruct semantics
from an output name. Fixed memberships remain parent allocations even when all of
their output axes have been removed. Different fixed keys cannot share an endpoint
source group. Missing selected endpoints are not recreated as zero-valued parents.
Persisted bindings retain the fixed keys for supported outputs.

## Per-row temporal classification

Ordinary single-root observe supports a versioned Dimension with
`label.via(mv.path(relationship)).at(fact_time)` in by and label predicates. It accepts
an unversioned or snapshot contribution root, including its native snapshot
partition TimeDimension as control. Validity contribution roots require a fixed
anchor. Matching runs before aggregation in one same-source left join on qualified DuckDB/Trino
time types. Missing snapshots, identities and NULL control preserve facts as
NULL labels; label predicates still follow nullable SQL truth. Explicit output
domains retain their existing coverage checks. No daily query loop, fallback
version or target min/max probe is introduced. Report time and control time
remain independent. `read`, `classify`, numeric reductions, multi-root Metrics,
windows and internal samples require fixed anchors. Exact temporal qualification
is owned by [temporal semantics](../temporal-semantics.md#output-axes-and-observation-time).
