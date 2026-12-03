---
name: marivo-semantic
description: Use for Marivo datasource setup and reusable semantic authoring or repair, including semantic gaps exposed by analysis. Guides demand framing, reuse, evidence, modeling, validation, and handoff.
---

# marivo-semantic

## Purpose and ownership

Use this skill to define datasources and reusable semantic objects that Marivo
analysis can reference safely. Enter when a business question needs new or
changed governed meaning, or when `marivo-analysis` identifies a reusable gap;
persistence triggered by analysis happens after that analysis is complete.
Keep question-specific calculations and presentation logic in analysis.

`marivo help authoring` selects the owning surface; focused Help owns constructors,
effects, constraints, and examples. `.show()` and structured errors own result
detail and repair. Project Python evaluated by `ms.load()` is
the semantic source of truth. The agent interprets evidence and drafts Python;
current business authority establishes reusable meaning.

Read only to resolve the current missing decision. Known identities use exact
lookup; unknown identities need bounded catalog browsing. Read an object page
when its meaning or construction mode is unclear, and a focused callable when
syntax or constraints are missing. Once the next useful call is supported,
write or run it. Supporting builders and related targets are options, not a
reading checklist; reuse business facts already supplied.

## Task boundary and exit

Use the host-selected interpreter and start from current project state. Select
the task's exit before acquiring evidence or changing definitions:

- Explain an existing definition: load and read the current catalog. Inspect
  complete captured entry definitions and their bounded cards. Focused Help owns
  discovery, canonical lookup and direct typed-object consumption.
  Readiness and preview are unnecessary for explanation.
- Set up or repair a datasource: reuse a suitable definition or register the
  required one, validate the requested connection, and stop at that outcome.
- Add or repair reusable semantics: identify the exact roots the parent task
  needs and author the smallest dependency-coherent slice that supplies them.
  Select checks according to the delivery goal and remaining risk.

Keep question-specific calculations and presentation in analysis. Return to
semantic authoring only when another reusable gap prevents the parent task.

## Reuse and business authority

Inspect current identities and definitions before mutation. Reuse matching refs,
repair the smallest conflict, and author only genuine gaps. Keep grain, identity,
time, units, additivity, cardinality, and guardrails explicit when they affect
interpretation.

When authoring or refining a semantic object, add search aliases for the terms
its users already use in their local language, grounded in established business meaning.

Model occurrence facts with ordinary entities and descriptive states with
dimensions when their meaning fits those contracts. Do not invent a transition
model or assume that a state field establishes a complete behavioral history.

Use `marivo help semantic.model` to select the definition problem, then follow its
object page for the stable decision checklist, legal construction modes, and
evidence limitations. Object pages link definition operations and expression
roles; native Deferred methods are discovered through these exact targets,
not through the generic Python Deferred type. Supporting values follow the
definition they support; temporal meaning has its own route from semantic Help.
Use `marivo help semantic.validation` when the unresolved question is what a particular
inspection or check proves.

Author dependencies before their consumers and build derived objects only from
governed dependencies. Never hide a guessed join or reusable business choice in
a downstream calculation. Names, timestamp-like columns, key candidates,
samples, and familiar formulas are evidence to evaluate, not semantic authority.

Before the first typed analysis use of a new or changed definition, every
material unresolved choice needs one current, non-conflicting authority:

1. the user's explicit request or answer in the current task;
2. an approved existing project definition;
3. attributable, sufficiently explicit project documentation or provenance.

When authority already establishes the meaning, proceed without asking for
redundant confirmation.
Otherwise name the earliest material choice, summarize the evidence and its
limit, ask one question, and stop before typed analysis handoff for the affected
branch. Continue independent authorized work. Do not create approval tokens or
batch unrelated business questions.

## Evidence and validation choices

Prefer physical metadata when it answers the modeling question. Acquire bounded
rows or profiles only for a concrete unresolved question. Governed `md.raw_sql`
is available for source-specific questions inspection cannot answer; its rows
remain terminal evidence. Every user-data read needs explicit positive row and
timeout requests; a returned-row limit is not a scan bound. When native timeout
settings are unsupported, disclose the missing time bound and continue within the
row and scope limits. Do not promise an end-to-end deadline. Reuse evidence only
when its source, schema, and scope identity still answer the current question.
Record unknown or conflicting facts instead of guessing.

A coherent slice is the smallest dependency set that can load and be reviewed
meaningfully: an entity with required fields and base metrics, a relationship
with participating fields, or a derived object with new governed dependencies.
It is not a one-object checkpoint loop.

Author the whole slice in Python, then run one `ms.load()`. Repair its structural
failures together, reload, and select every authored root by its canonical
kind/path identity. Inspect each object's kind and captured definition, then use it directly.
Do not add a separate verification checkpoint.

For analysis handoff, resolve every requested definition, then run scoped
readiness on the selected objects and inspect the expanded physical dependency
closure. Distinguish the requested definitions from checked dependencies and
directly ready physical inputs. Dependency readiness does not prove that the
parent analysis can execute; hand that qualification back to the analysis workflow.
Use online validation to check definitions against real source types and current
source drift; choose preview when scoped values answer a concrete runtime risk
or repair. Explicit data checks need a bounded scope. Read each report's scope, findings and repair; no
check establishes another check's result or business authority. Reuse completed
checks while their identity and scope remain applicable.

## Expression authoring boundary

Use `marivo help semantic.expressions` for expression roles, legal composition
and binding requirements. Keep construction mechanics with the focused Help
for the chosen definition; do not infer support from remembered Python recipes.
Do not reject an input solely because a same-path definition changed. Assess
whether the changed meaning still suits the question, and follow structured
repairs for incompatible inputs.

Reuse constructed fields and Metrics for reusable declarations and local
analysis expressions. A local declaration adds a business name and context.
Publication and source validation have separate evidence. Use an Entity
default time only when business authority establishes a shared contribution
clock. Fix an explicit field on a source reduction when it defines that
Metric's meaning. Define each legitimate time role separately and preserve
the clocks of composed branches. A branch without a contribution clock is independent of report time;
use that meaning only for an intended fixed baseline or unscoped quantity.
Physical readiness does not establish which clock the business rule requires.
New Measure permission is explicit business authority;
naming, filtering or arithmetic cannot grant it. Keep known units, contribution
roots, status-time constraints and sampling contracts with their owners.

Where model publication or execution is unavailable, report that boundary and
continue the parts of the task that construction and existing checks can
establish. Follow structured reauthoring errors without changing the intended
business meaning merely to make a declaration pass.

## Performance: time partition modeling

When choosing an Entity's default time or a Metric's business contribution time,
prefer a TimeDimension backed by physical time partition columns among candidates
that satisfy the established business meaning, required precision and timezone.
This lets downstream time filters target partition columns and can reduce scans.
Establish partition facts from source metadata and time meaning from business
authority; a partition column's name alone establishes neither.

Use an Entity default only for an established shared clock, and an explicit
Metric clock for a distinct business time role. Keep ingestion or snapshot time
separate from event time when their meanings differ. A daily partition cannot
replace a timestamp needed for intraday membership; expose both when needed so
analysis can combine a safe partition bound with the exact business-time filter.
Preserve physical column mappings and declared encodings through supported time
definitions. Partition-backed modeling enables optimization but does not prove
backend pruning.

## Delivery and return to the parent task

Leave authoring when its selected exit is satisfied. For analysis handoff, pass
the exact requested objects, their established business meaning, checks and
remaining limitations to `marivo-analysis`. Distinguish the requested definitions
from the report's `analysis_ready_inputs`; dependency readiness alone is not
execution proof. New semantics take effect in a new Session; the original
Session keeps its pinned semantic version and its results stay valid for it.
The analysis workflow owns subsequent computation, retained-result reuse and any
explicit request for new source facts.

For authoring-only work, report the slice, evidence and scope, material business
authority, checks performed, their outcomes, exact roots, and remaining risks.
Identify roots as ready only when readiness established that result. Disclose
data reads or source changes. If blocked, name the affected objects, all known
material blockers, and the smallest next action; do not hide blockers to fit
a fixed template.

## Hard boundaries

- Do not bypass Marivo safety with direct Ibis, DuckDB, pandas, backend clients,
  or ad hoc SQL.
- Caller-stated read-count, row, and timeout budgets override retries.
- Author credentials as references, never plaintext project source.
- Never substitute a physical column, guessed join, neighboring metric, or
  silent fallback for missing governed meaning.
- Follow focused help and structured repair; stop the affected branch when the
  public contract cannot produce the required definition or evidence.
