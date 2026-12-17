# Publish a resolution batch

Read only when summary/reply publication is authorized. Apply shared [GitHub write rules](../../gh-workflow-conventions/references/github-writes.md) before each write.

Refresh review threads, bodies and discussion targets before claiming completeness. Triage new actionable feedback. Prepare the unmarked UTF-8 summary and a JSON array with each target once, for example `["comment:123","followup:9:root:7","review:7:bounds","discussion:18"]`.

Use numeric REST IDs. Use `comment:ID` for a root. For a nested target supply `comment:ID:root:ROOT` or `followup:ID:root:ROOT` using the top-level thread ID verified from the thread or `in_reply_to_id`. Keep the latest actionable comment's ID in the marker and link its permalink. Stop on an uncertain root. For a review body or discussion, append the stable finding slug or exact heading after its ID when distinguishing items. Use `followup` only for genuinely new feedback on a previously marked same-head inline target. Run the [marker generator](../scripts/resolution_markers.py) from this skill with the verified full head.

```bash
python3 -B scripts/resolution_markers.py --head SHA --summary summary.md --targets targets.json
```

Append the returned `summary` marker to the summary and each `replies` marker to its matching reply. Regenerate after any edit or head change. The batch ID uses SHA-256 over sorted target identities and the summary with LF line endings and final newlines removed. Markdown spaces remain significant.

Check existing top-level and review comments before posting. Skip exact marker matches and inspect equivalent older summaries whose digest convention may differ. An unmarked reply provides evidence only. Avoid repeating a disposition when the marker is current and there is no new feedback. A same-head metadata or deferral update can still need a new summary.

Post one new summary per distinct batch; never rewrite prior summaries, replies, or PR metadata without explicit authorization. Link superseded text when useful. Include fixing commits, changes, validation/current CI, target-specific dispositions, and outstanding risks/gates. Cover body-only findings by stable marker/title instead of inventing inline targets. Lead with declined Blocking items and the required human decision.

For each addressed comment ID, look up its `reply_roots` value and send the reply to that top-level ID via `gh api repos/{owner}/{repo}/pulls/{number}/comments/{root_id}/replies -F body=@<file>`. The numeric ID and pull number are required; lowercase `-f` would send the filename literally. State the disposition and evidence, attribute the actual fixing commit, and explain basis-changing relabels rather than just repeating a new label. Capture each returned ID and verify its stored body/marker before the next write. Ambiguous outcomes require readback before retry; report definitive failures. Never mark threads resolved here.

After verified publication, re-request eligible human reviewers whose actionable targets this batch fully resolved. Exclude author, authenticated account, bots, informational/declined/partial-only reviewers, and existing reviewRequests. An exact no-op rerun does not re-request. Re-read open state/head/current requests, use the shared review-request procedure, and verify intended logins appear. Report permission failures or fallback comments distinctly from formal requests; reviewDecision is not proof of a request.

Re-read formal review and merge gates for the final handoff. Replies and passing checks do not clear another reviewer's CHANGES_REQUESTED.
