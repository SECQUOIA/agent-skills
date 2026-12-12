# First audit of deterministic checks in the shared skills

The audit covered the 17 shared skills at `df5e311`. Codex, Claude and Gemini
reviewed the same question independently. This pass moves repeatable comparisons
and marker generation into code. It leaves decisions about evidence, ownership
and permission in the workflows that make them.

## What runs where

| Operation | Executable check | Decision left to the operator |
|---|---|---|
| Validate the shared skills | [Metadata validator](../scripts/validate_skill_metadata.py) checks links to local Markdown headings in the existing validation job. | Review the meaning of the linked section and when agents reach it. |
| Sync a managed installation | [Installation status](../scripts/manage_installation.py) compares owned links and copy contents with the source, reports retired entries, and inspects configured hook modes. | Choose how to reconcile changes and whether to enable hooks. Client trust and actual invocation require separate evidence. |
| Assess CI | [PR evidence](../skills/gh-workflow-conventions/scripts/pr_evidence.py) checks the repository, PR, head, commit, pagination, context IDs and results. | Decide whether the correct events, attempts and jobs ran and whether skips are acceptable. |
| Inspect issue closure | [Closing query](../skills/gh-workflow-conventions/scripts/closing.graphql) and the same helper compare linked issues and text matches with the intended set. | Inspect unexpected matches, including examples and possible squash subjects. Verify the final message, merge strategy and base branch. |
| Review a PR | [Review check](../skills/gh-review-pr/scripts/check_review.py) compares changed paths, expands renames, checks head and finding markers and locates inline comments in exposed hunks. | Confirm the inputs are current, identify missing findings, judge severity and choose the verdict. |
| Reply to feedback | [Resolution markers](../skills/gh-address-review-comments/scripts/resolution_markers.py) generates the established summary, inline and follow-up formats from stable identities and UTF-8 text. | Decide which feedback is new and check for equivalent legacy posts before publishing. |

Only the heading check runs automatically in repository validation. The other
checks run at the steps linked from the skills. The GitHub helpers read saved
inputs and print results. They cannot observe a subsequent push, reserve a
publication target, grant authority or establish a successful write. Keep
live preconditions, writes and exact readbacks separate. No hook configuration
changes are part of this work.

## Remaining workflows and boundaries

- `gh-workflow-conventions` supplies the shared PR checks used by
  `gh-merge-pr`, `gh-issue-to-pr`, `gh-address-review-comments` and
  `submit-learnings`. The individual checks also support read-only evidence
  gathering for `explain-pr-to-me` and `gh-verify-review-resolution`. They
  cannot determine whether a response actually resolves a finding.
- `gh-review-pr` and `gh-triage-issue` still require technical review of
  changed behavior and reproductions. Full verification of a posted review,
  duplicate ownership and prior decisions requires current account and PR data.
- `apply-conversation-lessons` already includes an encounter ledger and a Git
  integration planner. `sync-secquoia-skills` now uses the installer's checks.
  Replay accounting and cumulative retry counts need trustworthy history across
  rebases, manual resolutions and resumed tasks. Counting the visible commits
  alone can miss earlier attempts.
- `literature`, `remote-runs` and `gh-pages-deployment` already provide or
  reuse executable citation, resource and HTML checks. Project-specific
  relevance, experimental validity and deployment provenance still need review.
  A future literature change could serialize overlapping index updates inside
  the CLI. A lock around a single command would cover only part of a session.
- `gh-julia-release` can eventually compare tag, registry and installed
  package trees from pinned inputs. A useful test needs both monorepo and
  standalone cases and must distinguish General from URL-only installs.
- `paper-writing` keeps scientific support and prose quality with the author.
  `council` keeps provider selection and synthesis with the lead. Determine
  model availability, billing and permission controls in the active client.

## Verification

Tests exercise stale and incomplete snapshots, mixed status types, commit-only
references, equal-size path disagreements, missing hunks, distinct follow-ups,
copy drift and broken heading links. A saved public PR supplied a real rollup,
commit history and paginated changed files. An isolated copy installation
exercised the helpers outside the source directory. No review, reply, merge
or other GitHub mutation was used to test these checks.

In disposable copies, removing the expected-head comparison initially escaped
detection. The strengthened fixture supplies an internally consistent rollup
for a different commit. Tests now detect that mutation as well as a cross-hunk
range, discarded Markdown spaces, a skipped heading lookup and an ignored copy
difference. These tests establish helper behavior. How reliably an agent invokes
each helper remains a separate behavioral evaluation.
