# Scientific and Numerical Verification

Use for changed scientific contracts, manuscript/formal-proof claims,
literature-backed recommendations, reported quantitative results, solver claims,
and requested benchmark work. Scope the audit to changed claims, equations, and
relevant call paths; generic code changes do not require a scientific audit.

## Requested formulation

When an issue names a mathematical, optimization, statistical, or scientific
formulation, preserve the formulation's required decision stages, observability
assumptions, variables, constraints, objective, and reporting semantics in the
implementation plan before coding. Do not substitute a relaxation, benchmark,
reporting-only approximation, or post-hoc bookkeeping for a requested model while
presenting the issue as resolved; if the exact formulation is impractical or
underspecified, stop with the gap, a faithful smaller slice, and the explicit approval
needed to proceed.

## Equations, units, and independent checks

Trace input, intermediate, and output units across conversion boundaries. Name the
inventory/normalization basis (total, contacted, remaining, and similar distinctions)
and verify a hand-computable conservation or reference identity where useful.
Document units and assumptions at public boundaries and in nonobvious fixtures;
use repository notation and docstring conventions. Do not annotate every obvious
assignment mechanically, and do not change runtime labels/metadata strings merely
to enforce a comment notation.

For piecewise/reduced models, test applicable continuity, ordering, bounds,
endpoints, and singular regimes. When generalizing a constant into a parameter,
check reduction to the previous case and representative physical-range behavior.
Use repository consumers to settle sign/fraction conventions. For multiplicative
rates, use the stated domain convention; compound/log averaging must respect actual
interval lengths when intended to map first to last value.

Expected values should have an independent basis. Check an assertion's direction
against the model before tuning tolerance; derive tolerance from numerical error,
solver settings, or an accepted physical accuracy. Do not repeatedly loosen a
constant to fit one machine. After conflict resolution, revisit only units/contracts
whose inputs or call paths changed.

## Formal proofs and manuscript claims

For proof-assistant work, separate kernel acceptance from semantic correspondence
and novelty. Map each claimed result to its formal endpoint, definitions,
quantifiers, hypotheses, and conventions; expose assumed bridges or weaker
endpoints. Counts and a clean build do not validate manuscript claims or external
numerical code.

For a formalization roadmap or admitted prototype, distinguish a type-checked
target interface from a completed theorem. Check the narrative's named interfaces
against the actual declarations at the deliverable's dependency pins, including
namespaces, binders, domains, and separate counts of definitions and theorem
targets when reported. A successful interface build does not certify admitted
mathematics; another repository's main-branch build is a different environment.

When independent source-first review is explicitly required, provide the original
conventions and version-specific passages separately from proposed diagnoses and
prior findings. Preserve the reviewer's source orientation before releasing those
assessments; bind actual read ranges and disclose prior exposure or later
supplements. Matching hashes and another reviewer's source reading establish
neither the recipient's reading nor semantic agreement. Apply the task's stated
ordering without imposing this staging on unrelated work.

When proof-route fidelity is requested, inspect every supplied written argument:
a paper may give multiple routes or omit a promised proof. Record where the
formalization follows, strengthens, replaces, or cannot complete those steps.
Add alternatives only within requested scope, retain valid prior proofs, and
disclose shared lemmas; alternate routes need not be independent foundational
checks. Report the inspected source snapshot, toolchain, trusted axioms/admissions,
and remaining unformalized claims. Distinguish gaps in exposition from false
statements, and seek counterexamples before labeling a theorem incorrect.

## Tables and literature

Parse committed parameter/provenance tables using their declared schema. Check
header/row widths, quoted delimiters, required dimensions, units, types, and missing
or assumed values; named readers can silently shift interior columns. Execute any
claimed consistency gate on the actual committed rows and consumer semantics.

For statistical summaries, pair each estimate and interval with the same estimand,
weighting, observation unit, cohort and endpoint. Equal-instance and equal-family
means can differ; a family-bootstrap interval need not describe the displayed
instance mean. Likewise, certification within a wall budget and at termination
under a solver-time budget are different endpoints. Verify labeled table cells
and passages against their producing fields; finding the correct numeric token
elsewhere in a document does not validate the claim being checked.

Trace quantitative and attributed claims to primary sources and their precise
locations, following secondary references when necessary. Scope dataset-specific
ranges to that dataset. A replication claim requires comparing the source's
reported result with the run and an explicit justified error tolerance, not merely
matching its inputs. A discrepancy should be reported before assigning its cause.
If attributing a changed result to one input, rerun the old input under matched
conditions or qualify that attribution.

When empirical literature informs a recommendation, match the claim to the tested
population/task, comparison, outcomes and uncertainty. A combined intervention
does not isolate its components; observational or historical comparisons alone
do not establish causation. A nonsignificant difference is not proof of no effect,
and preference/interest is not comprehension or transfer. Distinguish tested
findings from proposed adaptations and local heuristics, especially across delivery
contexts. Mechanical artifact checks do not establish improved human outcomes.

A DOI's valid redirect followed by publisher anti-bot 403/429 is not a broken DOI.
Verify mapping/title through the resolver or authoritative metadata, and distinguish
resolution from automated HTML accessibility. For BibTeX changes, check authoritative
author names and parser/style behavior for compound family names.

## Optimization claims

State objective sense, constraints, and decision-variable domains in optimization
problem statements, including binary versus spin conventions. Distinguish the
source problem from its encoded or penalized target before discussing guarantees.

Verify model class and algorithm guarantees. An `optimal` status, zero displayed
gap, or global MIP subsolver does not certify a nonconvex outer algorithm. Audit the
returned point against original equations, bounds, integrality, selection rules,
and selected disjuncts. Inventory required variables: restore recorded fixed choices,
but never invent missing free states from initial guesses or reference optima.
Call incomplete audits incomplete.

Completed exhaustive search establishes a global optimum over the enumerated
feasible domain. If a public status contradicts that guarantee or result metadata,
trace the getter and reproduce the discrepancy in the owning package. Treat a
confirmed status-reporting defect as upstream work within the authorized scope,
rather than rationalizing it as an intended algorithm limitation or preserving it
as the desired regression contract. Keep observed outputs truthful; a downstream
status override is not a substitute for repairing and testing the public contract.

For early-stopped child solvers, assess termination cause separately from returned
result validity. To verify that a parent integrates valid interrupted results, use
an independently checked child solution that improves its prior incumbent and
assert reconstruction and incorporation. Retaining the parent's old valid solution
does not prove integration. Inspect status filtering and result-scan ordering in
the exact dependency revision before assigning an adapter or upstream defect.

Before attributing an invalid reformulated solution to automatic compiler behavior,
inspect explicit penalty/encoding overrides and check the supported default path.
A deliberately insufficient override establishes a configuration failure, not a
default-selection bug. Use valid formulations in normal-use demonstrations; reserve
deliberately broken settings for examples whose stated purpose is failure diagnosis.

Separate raw reported bounds from certified bounds. Local solver failure does not
prove global infeasibility or justify globally valid cuts. For an early-stopped
minimization relaxation, its valid solver best bound is the lower bound, not its
incumbent objective. Match strengthening, domains, budgets, and capable direct
baselines when evaluating decomposition; distinguish feasible solution quality,
valid gap progress, formulation gains, and computational advantage.

For exhaustive samplers and enumeration oracles, enforce conservative limits on
compiled state dimensions, assignments, and memory before unchecked exponentiation,
state allocation, or solver dispatch. Compilation can add encoded/slack variables;
source variable counts are insufficient. Reject work outside the validated limits
and record the refusal; a timeout alone does not prevent memory exhaustion. Apply
guards to independent references too. Test oversized input and exhausted budgets
without allocating their state spaces, and prove the child was not invoked.

Compare total work across decomposition calls, not just child-call counts: binary
enumeration costs `2^n` assignments per child, with evaluation/storage costs that
can also depend on its model. Reserve work before each call against a shared run
allowance; report limits, reserved work, actual completed work, and failures. Choose
caps for the validated implementation and environment rather than generalizing
one fixture's safe size to other solvers.

## Requested performance/benchmark evidence

Define a bounded comparison and pin source, versions, resources, threads, settings,
and raw artifacts. Warm JIT paths symmetrically; distinguish setup from solve timing.
Pair median/selected duration with metadata from that repetition or state each
aggregation. Report confounders and mixed gains.

For seeded stochastic benchmarks, confirm the effective seed at backend dispatch,
including the compiled boundary when native forwarding is claimed, and reconcile
it with public metadata. A stored attribute, parent label, or zero-call control
does not prove forwarding. Exact repeatability controls must match solver-facing
inputs, initialization, schedules and completed work; use symmetric warmups and
nonbinding algorithm deadlines under a separate safety bound. Preserve sample
multiplicities when ignoring harmless row ordering. Equal seeds with unequal work
do not establish or refute exact repeatability. Later seeded controls do not
retroactively relabel earlier unseeded measurements.

When native parameter evidence qualifies a run, test the channel the worker
actually retains. Logs can omit default-valued parameters or start after setter
messages were emitted. A requested options dictionary or a partial nondefault
table does not establish every effective value. Prefer readback from the actual
backend immediately before dispatch, including defaults, with call/source
identity and timestamps; keep observed thread use as a separate check. Do not
manufacture textual echoes from requested settings. Fixtures built only from
invented setter lines prove parser behavior, not capture through the real adapter.
When a plumbing solve is outside budget, exercise that adapter's control
application/readback boundary without optimization and retain the coverage limit.

A reusable benchmark validation gate must bind executable dependencies, including
shared scoring/conversion code, runtime/backend identity and retained evidence,
rather than only modified adapter files. Exercise the actual parsed gate and
artifact hashes, rejecting missing or stale prerequisites before optimization.
Reuse measured evidence only when those bound inputs remain unchanged; gate
plumbing, documentation and derived audits can be checked without another solve.

Scope attempt counters and failure records to the producing run or campaign.
Carry earlier failed attempts into a continuing campaign's budget with explicit
provenance; a fresh reproduction records its own attempts instead of injecting
historical failures as new observations. Preserve the original campaign ledger
with its retained evidence, separately from new-run output.
Within a continuing campaign, retain each attempt's raw outputs before a retry
can overwrite them. Audit successful-attempt result rows separately from
cumulative reserved or consumed work, including failed attempts.

Compute each paired difference before aggregating across repetitions;
subtracting per-mode medians yields a different statistic. Retain aggregation/audit
code with reproducible benchmark evidence and check published tables, including
units, against the raw attempts.

Attribute costs to the operations actually inside the timing boundary. A broad
setup phase may include construction, conversion, copying and checks; isolate
the suspected operation before naming it a bottleneck. Keep ordinary, instrumented
and profiled runs distinct in job identity, exports and reports; verify the
exported groups rather than relying on richer raw metadata. Compare instrumentation
against ordinary controls and report its overhead. When profiling materially
perturbs runtime, use stacks for qualitative investigation, not ordinary-time
shares. Inclusive stack counts overlap and cannot be added as phase durations.

For attribution to one setting, compare solver-facing equations, bounds, ordering,
and initialized values, not just parameter names or dimensions. Separate explicit
model scaling from automatic solver scaling and retain matched default controls
within the authorized budget, or narrow the conclusion. Distinguish archived
execution inputs from later reconstructions.

Staged savings use absolute time deltas over baseline-to-final savings; measurements
against different baselines are non-additive. A process launched before an artifact
writer fix continues using old code: classify outputs by producing revision/process
and recapture or exclude affected artifacts explicitly.
