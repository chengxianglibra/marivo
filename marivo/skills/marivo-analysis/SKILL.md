---
name: marivo-analysis
description: Use when a user wants to answer a business question or continue a Marivo investigation over governed entities, fields, metrics, or persisted analysis artifacts. Guides analytical judgment, evidence continuity, semantic handoffs, and stopping.
---

# marivo-analysis

## Purpose and ownership

Answer the business question with bounded, governed facts. The agent owns
method choice, interpretation and completion; semantic objects own reusable
meaning, and the Analysis DSL owns typed computation.

Start unknown capabilities at `marivo help analysis`. Focused Help owns
signatures, constraints and examples; type Help owns operation discovery.
Population/AnalysisFrame `.show()` owns captured
facts and bounded audit summaries; persisted Frames expose committed audit directly. Structured errors own the current repair.
Use the host-selected verified environment, not private source or remembered
signatures. Construction, execution support and business suitability are
separate facts.

## Bound the answer

Identify the smallest result that answers the request before choosing operations.
For a single value with established meaning and a fixed scope, observe that
quantity and answer with its value, period and necessary qualifications. Add
comparison windows, trends, breakdowns or explanations only when requested or
needed to resolve a concrete doubt that could materially change the answer.
Each additional read or transformation must close an identified answer or
evidence gap; useful background alone is not a reason to expand the task.

## Governed inputs and question-scoped meaning

Compose question-scoped quantities over governed inputs when their business
meaning and required aggregation authority are established. Naming a local
quantity does not require reusable publication. Use `marivo help semantic.expressions`
for the shared expression roles; absence of a published Metric with the same
name is not itself an authoring gap. A new business assertion, such
as authorizing a row quantity to be summed, belongs to the semantic workflow
when that authority is unresolved.

For a time-scoped or time-grouped question, inspect the contribution clocks
already defined by the governed Metric. A composed Metric may use different
clocks for different branches, while independent branches retain their scope
and repeat only across already established output coordinates. Check the captured per-column
time interpretation when reading mixed formulas: a common calendar bucket does
not establish a common business-object cohort. A repeated fixed denominator
is not additive across time. Use an established Metric for the intended
time role, or route unresolved reusable meaning to semantic authoring.
Clarify the business time role when plausible choices would change the answer.

## Performance: time partition filtering

For time-bounded analysis, first consider filters on governed TimeDimensions
backed by physical time partition columns to reduce source scans. Prefer them
when they preserve the requested business time, precision, timezone and row
membership. Keep the Metric's contribution clocks and exact business-time
conditions; a coarse partition range can supplement a finer time condition.

Add a partition bound only when established partition semantics show that it
includes every required contribution, including history needed by windows and
each formula branch. Explicit field predicates remain fixed when windows expand.
Do not assume ingestion partitions match event time or exclude late arrivals and
backfills. If a safe bound is unknown, retain the correct time filter without
inventing one. Partition predicates enable optimization; claim actual pruning
only with backend plan evidence.

## Analytical judgment

Apply only the distinctions that affect the requested answer; these are not a
checklist requiring additional queries:

- Identify the counted domain: complete distinct members or coordinate tuples,
  source contributions under the selected conditions and time, or current
  Frame rows. Selected members can have no facts, and one member can contribute
  several facts; preserve the denominator and qualify claims that generalize a
  selected segment to the whole population.
  Interpret rates and growth with their numerators, denominators and absolute
  changes; distinguish percent change from percentage points, and qualify
  comparisons with small or near-zero baselines.
- Keep population selection, contribution time, report time and internal sample
  time distinct. Use a report TimeScope for range-only totals or an explicit
  CalendarAxis for time grouping.
  Treat explicit field predicates as fixed source constraints. A window can
  read earlier contributions while preserving those constraints and the chosen
  output coordinates. Incomplete or unknown source coverage cannot establish absence.
- Distinguish statistics over current result rows from aggregation of an
  original Metric. They may describe different quantities; preserve grain,
  units, weighting, and additivity when choosing the intended calculation.
- Choose output grain independently of member scope. Ordinary observation
  computes the overall Metric; preserve member identity explicitly for member
  screening, comparisons or association. Ordinary time grouping retains actual
  contribution-supported coordinates. Request an explicit Population when the
  business question needs every date or date/member combination. Preserve attribution
  partitions before reducing them, and use current-row statistics only when the
  question concerns the represented rows rather than the original Metric.
- Establish the comparison baseline and comparability before interpreting a
  difference. Algebraic attribution and association do not establish cause;
  forecasts describe model outputs under assumptions, not observed outcomes.
- For date comparisons, consider business days, weekends, holidays, shifted
  workdays, seasonality and operating hours. Choose a baseline suited to the
  question and disclose material calendar differences that remain.
- Distinguish unfinished periods, delayed data and outcomes that have not had
  time to mature. Compare compatible effective cutoffs or observation durations;
  otherwise qualify the comparison or state why it is not yet supported.
- Distinguish changes within groups from changes in their relative shares.
  When composition could change the conclusion, examine it before attributing
  an overall movement to improved or worsened performance within groups.
- Before explaining a discontinuity as business change, consider known changes
  in definitions, instrumentation, coverage, backfills or systems. Disclose
  unresolved measurement changes that could explain the movement.
- Treat patterns selected after inspecting many groups, windows or relationships
  as exploratory. Rechecking the same selected data is not independent
  confirmation; qualify claims for selection and repeated comparisons.
- Distinguish reopening committed output, postprocessing exported values, and
  constructing explicit new source inputs against current data. Choose according to the
  question's freshness need; continue typed computation from the retained Frame.

Apply only checks that could change the current conclusion. Do not silently
exclude holidays or outliers, change weights, or alter the question to make a
comparison work. Exact methods and admitted inputs come from live Help and
captured object facts, not a fixed operator recipe.

## Question-driven decision loop

Enter at the unresolved decision. A simple question may need one round; existing
work may already supply the inputs or results. Reuse established facts and
completed checks instead of restarting the workflow. Reuse relevant identities,
definitions and evidence without inheriting an earlier task's windows, analysis
plan or delivery checklist. Old helpers do not establish current API support;
use current Help for missing syntax and prefer direct supported calls when a
wrapper adds no value.

### Identify the remaining answer and evidence gap

Identify what the user still needs to know and what evidence would support it.
Preserve the requested population, governed meaning, time window, comparison
direction, selected cohort or top-N set, accuracy, and completeness. Keep this
framing proportional to the task; it does not require a separate document.

Distinguish missing reusable meaning, a missing computation, incomplete
coverage, and an interpretation that the available evidence cannot support.
Reuse exact semantic objects, a current analysis-ready handoff, and relevant
committed results. Readiness checks physical dependencies, not published
expressions or method execution support; repeat it only for a missing input.

### Choose the next useful step

Choose work that can materially change a required answer, recommendation, or
limitation. Prefer the smallest sufficient typed analysis chain for the next
decision. Batch known, compatible work when it shares meaningful computation
or its results are needed together. When the host supports staged delivery,
hand off the first checked result that answers a core part of the question
before preparing independent follow-up work. Keep any batch within the host's
delivery milestones, including the user's requested result order.

Choose disclosure for the current gap:

- Unknown method: start at `marivo help analysis` and follow the current
  information gap. Decide whether the question needs new source facts or work
  over retained values; use focused Help to establish the operation's inputs
  and effects before evaluation.
- Unknown identity: search or browse bounded Catalog candidates and compare their
  complete business definitions and restrictions. Preserve canonical identities
  across calls. Definitions are fixed within a Session; when comparing across
  Sessions, assess changed definitions against the current question without
  assuming earlier results were recalculated. Focused Help owns lookup and
  binding mechanics.
- Missing syntax or precondition: read the exact callable Help.
- Missing captured facts: read Population/AnalysisFrame `.show()`; use `frame.output_names`
  for complete names. Type Help lists operations when the next method is unknown.
- Missing saved output: reopen the exact persisted Frame and read its audit; use recovery
  guidance only when its identity or Session is missing.

Stop browsing once the next useful operation is supported. Related routes and
complete method lists are options, not prerequisites. Do not read sibling pages
or reconstruct signatures before trying a documented call. Logical construction
can proceed without values; evaluate when the next decision needs values.
Connectivity and readiness do not qualify the selected method.

Compose compatible operations for the next decision before evaluation, and
continue from the returned complete Frame. For independent analyses that need
the same costly input, reuse its retained result if it preserves the required
scope, grain, fields, coverage, and freshness. Compare retention and read costs
with separately filtered source evaluations. Keep the Frame in memory while
accessible. When a concrete continuation needs the same values in another
process, persist the needed Frame and retain its exact identity before ending
execution. A one-shot answer can stay in memory.
Use `marivo help analysis.execution` for evaluation, retention and reopening mechanics.

Keep method changes separate from data refresh. When correcting an operation or
its parameters, reuse still-valid completed inputs and preserve unaffected work.
Reevaluate sources only for a concrete need for new facts, not to recreate values
already available in a retained Frame. Check that retained inputs still fit the
question's scope, grain and freshness requirements. A new source question generally
needs explicit governed inputs. An eligible saved Frame can retain observations for
explicit attribution after reopening; that request can read fresh source values under
the Session's pinned semantic version. Logical construction alone does not establish
that business rows were read.

### Read the result and update the answer

Inspect the returned Frame with `.show()` and follow
`marivo help analysis.results.inspect` for captured result facts. Use saved actual
source reads to understand when and where inputs were read, and original method
facts to understand method assumptions. Inherited reads retain their original
scope; they do not restate the current filtered domain or complete conditions.
Assess the facts that could change the conclusion: exact identity and scope,
comparison alignment, completeness, missingness, reconciliation,
uncertainty, and material warnings. Consider whether few observations, extreme
values or short-term fluctuations dominate the result before generalizing it.
Distinguish observed differences, statistical evidence and business importance.
An elapsed period or unchanged repeated totals do not prove source completeness.
Use relevant coverage or arrival evidence when a concrete completeness doubt
matters; if unavailable, qualify the answer rather than infer that data is complete.
Do not repeat mechanical checks already owned by the DSL or treat its guarantees
as proof of business validity.

Update what is supported, what remains an interpretation, and what is still
unknown. Do not turn missing values into zero, partial coverage into complete
coverage, or a point forecast into certainty. Continue only for a remaining
material gap; otherwise complete the answer.

## Boundaries and handoffs

### Semantic authority and persistence

Use governed definitions, business calendars and relationships for reusable
business meaning.
Analysis may choose question-specific windows, cohorts, policies, and runtime
expressions over governed inputs. It must not invent a physical-column meaning,
join, substitute metric, or reusable definition to make an analysis proceed.

When analysis reveals a missing reusable semantic definition, tell the user
what is missing, why it matters, and that it should be persisted through
`marivo-semantic` for future reuse. Include any candidate meaning and unresolved
business choices in the handoff. A question-scoped expression is not a persisted
semantic definition; do not silently promote it to organizational truth.

Do not change semantics during an analysis. A Session analyzes one pinned
semantic version, so fill a gap with a question-scoped expression or `md.raw_sql`
and disclose it in the answer. After the analysis is complete, hand reusable
authoring or repair to `marivo-semantic`, reusing existing scope and
authorization; new semantics take effect in a new Session. Ask only for material
unresolved business meaning or missing execution scope. A blocking gap pauses
only the affected branch; a future reuse recommendation need not block a valid
question-scoped calculation. Keep unpersisted definitions visible in the final
answer.

### Typed computation and terminal exits

Before calling a calculation custom, classify its intent against live capability
Help. Keep supported analysis in typed flow. A failed precondition is not an
unsupported method; follow structured repair and disclose a blocked branch when
the public contract cannot produce its required evidence. Do not bypass it with
direct Ibis, DuckDB, pandas readers, backend handles, ad hoc SQL, or uploads.

Before exporting, identify whether requested typed work remains and read
`marivo help analysis.analysis_frame.read_page` for the export boundary. Continue
supported work from retained Frames. When original contributions or new
attributes are needed, use `marivo help analysis.analysis_frame.attribute` to
check the current input requirements. If the retained result cannot support
that source question, rebuild it explicitly from governed inputs and the
selected joint keys. Keep historical parent values distinct from newly read
facts; recovery and current-row statistics cannot substitute for missing source
meaning. Arranging, plotting, labeling and formatting saved values are
presentation; numerical arithmetic is not automatically presentation.
For a method outside the installed surface, first complete supported upstream
work, then preserve exact inputs, assumptions and rerunnable external calculations.
External outputs do not inherit typed Frame guarantees. Retain the original
Frame as evidence, and do not treat exported or externally calculated values
as a substitute for governed inputs.

Use `md.raw_sql(...)` only for a concrete source-specific question public
inspection cannot answer, provisional terminal analysis when typed inputs
cannot be established, or a semantic gap found during analysis. Read `marivo help datasource.raw_sql`, preserve access
budgets, and disclose scope, truncation, and semantic gaps. Raw SQL cannot replace
available governed definitions or settle missing business meaning. Keep its
provisional results separate from canonical Frame results.

### Evidence continuity

Use one question-scoped Session and retain its exact identity and the identities
of saved Frames needed across rounds. A Session pins the semantic version when its
Catalog load executes authored files; an empty project stays unpinned, and an
unregistered version cannot be pinned. Resume and `get_or_create` reuse a pinned
version and do not see later semantic edits. Start a new Session when the question
needs new semantics; its Frames cannot be compared with the old Session's. Keep
these available to subsequent execution;
a description of earlier results or an implicit latest result is insufficient.
Use the existing Store and public recovery surface for saved data.

Use `marivo help analysis.sessions` for recovery mechanics. Never replay source
queries or reconstruct displayed rows to conceal missing retained state. Local
committed results are trusted; recovery does not establish current semantic
authority, source freshness, causality, or suitability for the question. If a
current observation is needed, make it explicit. If recovery fails, disclose the
affected branch and continue independent work. Follow the structured repair when
a saved identity or publication outcome is unavailable; any explicit resubmission
must remain distinguishable from recovery and respect the original access budget.

### Scope and resources

Choose input scope and external runner resources deliberately. Preserve
caller-stated access budgets and the requested method, accuracy, and completeness
through retries and continuations. Failure does not authorize sampling,
truncation, relaxed precision, or an easier population. Disclose incomplete work
and resolve any necessary change to the question before proceeding with it.

### Working files

When execution needs temporary scripts, intermediate exports or debug output,
keep them under `<project_root>/.marivo/work/<task-name>/`, isolated by question.
Reuse that task directory for continuations without overwriting another task's
files. Create it only when files are needed; a simple answer need not produce files.
Run scripts from the existing project root with its configuration and Session;
do not create another Marivo project or `marivo.toml` just to hold working files.
User-specified paths take precedence. Maintained code and requested deliverables
belong at their intended destinations rather than in temporary working storage.
Keep cleanup within the current task directory: `.marivo/` also holds persistent
state, including the analysis Store. Working files do not replace persisted Frame
identities for cross-process recovery.

## Completion and communication

Finish when every requested analytical transformation and answer is supported
or explicitly blocked with its smallest missing evidence or definition. A saved
result alone does not establish that comparisons, denominators or other
required transformations were completed in typed flow. Answer in the user's business vocabulary:
state the requested values or supported direction and magnitude, with material
uncertainty; distinguish computed facts, interpretation, recommendations, and
hypotheses; disclose material warnings, omissions, terminal exits, and unresolved
semantic persistence needs.

Retain supporting definitions, scope and available Session and saved Frame identities
without exposing runtime bookkeeping unless an audit is requested.
Match delivery to the request: a single-value answer normally needs only the
value, period and material limitations. Exports, reports and reusable scaffolding
are not default deliverables; choose them only for a requested output or a
concrete continuation need.
Stop exploring once answers and limitations are complete. Delivery or publication
uses an independent capability when requested.
