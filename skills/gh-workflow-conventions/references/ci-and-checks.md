# CI and Checks

Use when judging checks, reruns, required gates, or workflow changes. CI evidence
belongs to a repository, exact head SHA, event, run, and attempt.

## Complete a published PR

For any authorized push to an open PR or CI-checked branch, including
implementation, review-fix, skills-submission, and documentation or manuscript
updates, verified current-head CI is part of delivery when CI is configured. Keep
observing ordinary queued/running checks with progress updates. Bounds on
individual watch calls do not end this work; a draft PR, non-code commit, or
passing local tests does not remove the CI gate. Diagnose failures and complete
authorized fixes within the owning workflow's cumulative attempt limit. Do not
dismiss a red check on the pushed head as pre-existing or unrelated merely
because the new commit touched other files: inspect the failing logs, fix
straightforward branch-owned failures (such as lint, formatting, or regressions
introduced on that branch) within the fix budget and re-verify green CI, or, if
the failure is external, already failing on the base branch, or requires changes
outside authorized scope, report the exact failing check, root cause, and options
instead of silently handing back a red PR. Keep draft, review, and merge decisions
within their existing authorization and policy.

Honor explicit local-only, status-only, or no-CI-wait limits; a terse request to
push or add commits to a PR narrows follow-up actions (such as comments, reviews,
or merges) rather than waiving CI verification. A user stop, an explicit overall
time/resource limit, a demonstrated external blocker, or an exhausted fix budget
can require an incomplete handoff: report the exact head, unfinished checks,
evidence for the stopping reason, and remaining action. Ordinary CI runtime or one
watch timeout is not such a blocker. Read-only CI status requests may report the
current state without waiting for completion.

## Observe the actual head

1. Resolve current `headRefOid`. After a push, if the rich PR view still shows the
   old head, check the remote branch ref and narrow REST PR head before watching.
2. For a PR, use [PR evidence](github-operations.md#pr-evidence) in `checks`
   mode to classify the current head's rollup. Inspect applicable workflow
   triggers separately. Empty checks just
   after a push can mean they have not registered; continue polling under the
   completion gate above. A watch exit code is never the verdict.
3. After every watch, separately read structured state and conclusion for the
   verified head. Distinguish passed, failed, pending, skipped, gated, and not
   triggered. Do not substitute local tests or a manual dispatch for an absent
   required PR event/context.

`checks` interprets CheckRun conclusions and StatusContext states separately.
The legacy combined `/commits/<sha>/status` endpoint omits Actions CheckRuns. Use rollup or
`/commits/<sha>/check-runs`; run IDs in check URLs can help when run-list data lags.

For cross-repository PRs, inspect source-fork runs for the exact PR head before
declaring hosted CI absent or proposing workflow-policy changes. An empty upstream
rollup does not establish absence. Apply the event, attempt, log, and actual-test
execution checks below to qualifying source-fork runs, including push runs. Report
that evidence separately from checks attached to the upstream PR, and assess it
against live merge requirements: it cannot replace an enforced upstream context
or required PR event. Discovering usable CI evidence does not authorize settings
changes.

Use bounded watches/polls within the client's per-command duration. Inspect
current state after a harness timeout; it does not prove the run is stuck. Switch
from noisy watch output to compact run/job polling when useful. Run a poll's status
query once in the foreground before looping or backgrounding it, and make the loop
stop and report when the query fails or returns nothing parseable. Discarding its
stderr into a loop condition turns an unsupported flag (`gh pr checks --json` on
older `gh`) into an endless "pending"; `gh pr view --json statusCheckRollup` or the
check-runs API is a portable query. Keep queued jobs
with no runner, external statuses, and zero-run integration suites distinct.
An inert suite is not code CI: establish whether a code producer or required
context should exist before classifying absence. Missing steps in an in-progress
job are not evidence those steps were omitted.

When several agents need the same CI result, designate one watcher for the
repository/head and relevant run set; the coordinator may assign that read-only
role to a helper. Share observations with head, run/attempt, and observation time
instead of starting duplicate polls. A changed head or rerun needs updated
evidence. The publisher still refreshes live gates immediately before acting.
Use [rate-limit recovery](github-troubleshooting.md#rate-limits) when throttled;
do not multiply retries across workers.

## Batch writes and concurrency

Before successive merges or pushes whose individual runs must be preserved,
inspect the effective workflow/job concurrency groups, cancellation expressions,
and queue settings for the affected events. GitHub's default single pending slot
can replace an older pending run even with `cancel-in-progress: false`; a
configured multi-run queue can retain it. See [GitHub's concurrency rules](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency).

Before the next triggering write, wait until an earlier needed run leaves a
replaceable pending slot, or finishes if running work would be cancelled.
Re-read its actual state before proceeding. Do not serialize independent groups
or queues that preserve the needed runs. When policy requires only the final
combined run, report superseded runs accurately without inventing a gate for
each intermediate commit. Use the existing observation budget; queue pressure
does not authorize workflow/settings changes or manual cancellation.

## Events and actual execution

- After draft → ready, inspect whether `ready_for_review` is a configured trigger.
  If it is, require the new run set even on the same SHA; group duplicate names by
  run ID/time. If it is not, do not wait for a nonexistent transition run, but
  disclose any heavy tests the draft condition skipped.
- A green lane with `continue-on-error`, draft gates, or conditional steps may not
  have tested the change. Verify relevant tests executed before citing that lane
  as coverage. Checks restricted to base pushes, merge queues, tags, schedules, or
  manual dispatch do not guard PRs; when a PR changes workflows, manifests, or
  lockfiles consumed only outside PR checks, verify the affected steps or locked
  install (including peer compatibility under `--no-deps`) before merging.
- A downstream status can fail because its producer was label-gated or skipped.
  Establish that producer condition before proposing code changes; apply labels
  or rerun gates only within the authorized workflow and report permission limits.
- A green `workflow_dispatch` does not validate a job gated on `push` or another
  ref/event. After fixing an external prerequisite, rerun the qualifying event
  when authorized. Use a full rerun when an upstream artifact is required.
- After reruns, read `run_attempt`, latest job IDs (`jobs?filter=latest`), and logs
  for that attempt. Do not mix prior failures with carried-forward successful jobs.
- Changes to `GITHUB_TOKEN` merge automation must account for suppressed downstream
  push workflows. Verify the authorized deployment path on the actual merge SHA.
  Keep privileged `pull_request_target` listeners on trusted metadata/base code;
  do not execute contributor code with privileged credentials.
- Job permissions apply to every step and matrix entry. When only an upload needs
  extra credentials or `id-token: write`, prefer a small job that consumes the
  verified report artifact without running contributor scripts. Repository read
  access does not prevent an identity token from authorizing external writes;
  assess that service's trust conditions and fork/Dependabot behavior separately.

## Failure attribution

Read failed-job metadata, annotations, and nonempty logs before editing code.
Missing runners, failed dependency installation, precompile instability, or a
`gh-pages` non-fast-forward deploy collision may be environmental. Compare an
appropriate base run, tool/dependency versions, and execution phase; matching
manifests alone do not prove the PR cannot cause an install failure. One authorized
bounded rerun can test a suspected transient failure. Preserve a still-red required
check as a merge gate even when its likely cause is infrastructure.

Before rerunning a failed matrix, inspect `fail-fast` and distinguish failed jobs
from siblings cancelled before completing verification. If an unchanged
reproducible failure would be included in `--failed`, prefer an authorized
targeted rerun of cancelled jobs using
`gh run rerun --repo OWNER/REPO --job <databaseId>`, checking the
dependency scope, or report the remaining coverage gap. Inspect the exact job via
`gh api repos/OWNER/REPO/actions/jobs/<databaseId>` before and after the rerun.
Refresh the run's latest jobs separately to verify the new attempt. Preserve the original
failure in the handoff; recovered sibling coverage does not make the workflow green.

For warning-only docs builds changed by the PR, compare relevant warnings with
base evidence when needed to establish a regression. Read final build logs rather
than intermediate-pass output. For a new strict gate, separate repository-owned
errors from third-party reachability; demonstrate any authorized suppression and
retain meaningful local validation. Never weaken CI solely to turn it green.
Validate workflow edits with `actionlint` when available; a YAML 1.1 parser can
interpret `on` as a Boolean and does not validate Actions semantics.

## Live merge requirements

Resolve the live `baseRefName`; URL-encode branch names in REST paths. Consult the
branch object, detailed protection when accessible, and applicable branch rules:

- `branches/<base>` exposes `protected` and summary protection.
- `branches/<base>/protection` may require Administration read access.
- `rules/branches/<base>` exposes applicable rules.

Moving a step out of a required lane can remove its enforced merge gate even if
the new job still fails strictly. Compare the old/new check graph with native
required contexts and custom merge automation. An automation rule requiring all
reported checks does not make a new context required for human merges. Preserve
the gate through settings changes only when authorized; otherwise prepare the
exact required-check change and report that remaining action.

A detailed endpoint's 404 does not override `protected: true`. Report an exact
approval count/context only from a successful settings/rules response. A specific
plan-feature error can establish a plan limitation; generic 403 remains ambiguous.
Use live `reviewDecision`, merge state, threads, and checks without inventing gates.
`BLOCKED` can reflect unresolved conversations, not approval count; replies do not
resolve threads. For required code-owner review, inspect CODEOWNERS at the proper
ref and use its last matching rule to identify eligible owners.

When a review exception is requested, distinguish PR authorship from the actor
performing the merge. GitHub's classic `bypass_pull_request_allowances` applies to
the actor across PRs and can also bypass required PR creation. An author-only
request does not by itself authorize that broader allowance; explain the scope
and obtain authorization for it or use a mechanism matching the requested scope.
Preserve existing bypass entries and unrelated protections. Read back both the
exception and the required CI checks after an authorized settings change.

An aggregate `REVIEW_REQUIRED` or `BLOCKED` can remain after an actor-specific
review exception is configured. Establish its applicability from the live policy
and authenticated actor, not the aggregate label alone. The exception does not
waive CI or unresolved blocking feedback. For a client-only merge refusal after
these gates pass, follow [CLI troubleshooting](github-troubleshooting.md);
do not turn a review exception into a blanket admin bypass.

Stacked PR gates and CI branch filters depend on the current base. After a parent
merges, re-read siblings' bases: keeping the parent branch can leave them targeting
that branch. Retarget only within authorized scope and re-evaluate gates and event
coverage. `gh pr merge --auto` can merge immediately when nothing is enforced;
verify expected required contexts before enabling it.

For Pages runtime/build-source mismatches and published-content evidence, use
[gh-pages-deployment](../../gh-pages-deployment/SKILL.md); a successful custom
build does not validate a separate legacy Pages publisher.
