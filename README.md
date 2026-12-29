# SECQUOIA Agent Skills

Shared workflow skills for Codex, Claude Code, and Antigravity. Each folder in [`skills/`](skills/)
contains a `SKILL.md`; Codex also uses its `agents/openai.yaml` sidecar. This repository
is the source of truth, with changes reviewed through pull requests.

## Included workflows

| Skill | Purpose |
|-------|---------|
| `gh-triage-issue` | Reproduce a bug and publish evidence and acceptance criteria |
| `gh-issue-to-pr` | Implement an issue and open a focused draft PR |
| `gh-review-pr` | Post a maintainer review verdict |
| `gh-address-review-comments` | Implement requested fixes and reply to review feedback |
| `gh-verify-review-resolution` | Verify existing feedback; publish only when requested |
| `gh-merge-pr` | Verify readiness and merge a PR |
| `gh-julia-release` | Publish through Julia General or a documented URL-only release workflow |
| `gh-pages-deployment` | Diagnose, enable, or update GitHub Pages and hosted documentation sites when requested |
| `gh-workflow-conventions` | Shared GitHub policy and reference routing |
| `explain-pr-to-me` | Explain a PR without publishing or editing project files |
| `apply-conversation-lessons` | Make requested, evidence-backed improvements to existing skills |
| `submit-learnings` | Safely sync and submit a personal learnings branch |
| `sync-secquoia-skills` | Sync merged skills while preserving pending local learnings |
| `remote-runs` | Prepare, supervise, recover, and retrieve CPU/GPU experiments on external servers |
| `literature` | Maintain a project-local literature knowledge base with deterministic ingestion, extraction, and citation checks (adapted with permission from [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills)) |
| `council` | Convene a read-only multi-model or multi-adviser council across CLIs, native subagents, or T3 Code and synthesize one evidence-backed answer (adapted with permission from [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills)) |
| `paper-writing` | Shared standards for drafting, editing, and reviewing scientific papers, preprints, thesis chapters, mathematics, and computational experiments (adapted with permission from [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills)) |

See [the issue-to-release pipeline](PIPELINE.md), [contribution workflow](CONTRIBUTING.md),
and [behavioral evaluation guide](evals/README.md). Install the whole set: sibling
references connect these workflows and break if individual folders are installed alone.

Every skill works in a single-agent workflow. Helpers are optional and follow the
[delegation contract](skills/gh-workflow-conventions/references/delegation.md):
bounded assignments, owned workspaces/resources, evidence tied to the actual
changes, and one coordinator for integration and publication. Solo use requires
no agent configuration or coordination records. Concurrent independent publishers
must arrange ownership rather than treating duplicate markers as locks.

## How to use the skills

After running `./install.sh`, start a fresh session so your client discovers the
skills. Invoke any skill explicitly with `/<skill>` in **Antigravity** or
**Claude Code**, or `$<skill>` in **Codex** (examples below show `/<skill>`;
substitute `$<skill>` in Codex). Narrow any workflow's write scope explicitly in
your prompt (for example, *"local diff only, do not push"* or *"draft PR only"*).

In T3 Code, type `$` to pick a skill from the active provider. Use `/model`
to choose the main model. The [composer shortcuts](https://t3.codes/docs/keybindings)
are Ctrl+Shift+M for model and Ctrl+Shift+E for effort (Cmd on macOS).
Use an [@model mention](https://t3.codes/docs/composer) to name an adviser
without changing the main model. For example, `$council Ask @opus to challenge
the assumptions in this plan.`

### Research and multi-model advice

- **`literature`** *(project-local literature knowledge base — requires `uv`, optional `pdftotext`)*:
  - Start or expand a literature review (discovery rounds):
    ```text
    /literature Build a literature review on MINLP cutting-plane methods for this project, focusing on open benchmarks and recent polyhedral relaxations.
    ```
    Initializes a **git-ignored** `<project>/literature/` KB (`papers/`, `topics/`, `runs/`, `inbox/`, `scope.md`), queries scholarly APIs through paced `lit.py get`, extracts page-anchored `fulltext.md`, validates `[[slug]] p.N` citations with `lit.py check`, and finishes with a complete numbered list of any paywalled (`access: none`) papers.
  - Add specific papers or supply paywalled PDFs (direct batch / promotion, no discovery rounds):
    ```text
    /literature Add the PDFs in literature/inbox/ and DOI 10.1000/example to our literature knowledge base.
    ```
  - Configure your polite-pool scholarly API email once with `./install.sh --lit-email your.name@institution.edu` (stored with `0600` permissions in `~/.config/lit/contact-email`; override with `LIT_CONTACT_EMAIL`). For higher Semantic Scholar rate limits, put your key on one line in `~/.config/lit/semantic-scholar.key` (`chmod 600`). Because `<project>/literature/` stays git-ignored so copyrighted PDFs stay out of version control, back it up outside Git if needed. Run `skills/literature/scripts/lit.py check <project>/literature` anytime to validate the KB directly.

- **`council`** *(strictly read-only multi-model or multi-adviser synthesis; also triggers naturally from "ask the council …")*:
  - Cross-client multi-model council using installed `codex`, `claude`, and `agy` CLIs (enforced read-only sandboxes):
    ```text
    /council Ask Codex, Claude, and Antigravity whether we should refactor our solver interface. Keep backward compatibility with v2 configs as a settled constraint.
    ```
    Writes one neutral brief (without the lead's conclusions), dispatches advisers in parallel with read-only flags, verifies disputed claims against primary files rather than voting, and returns one concise synthesis (plainly noting any failed or unavailable adviser).
  - Fast single-client council (native read-only subagents only, no external CLIs):
    ```text
    /council Use native subagents only to diagnose why tests/test_solver.py flakes and challenge our current hypothesis.
    ```
  - In **T3 Code** (when `t3-code` MCP `delegate_task` tools are active): the same prompt automatically routes to async `delegate_task` advisers across your configured T3 providers (`claudeAgent`, `codex`, `antigravity`).

- **`paper-writing`** *(shared scientific writing standards; triggers implicitly when drafting or editing manuscripts, or explicitly via `/paper-writing`)*:
  - Draft or revise a manuscript section from verified results:
    ```text
    /paper-writing Revise Section 4 to present the final method and benchmark results clearly for Mathematical Programming, keeping development history out and checking every number against results/summary.csv.
    ```
    Applies shared defaults for argument structure, positive scope framing, citation verification, mathematical exposition (`references/math-and-experiments.md`), overview figure design (`references/overview-figure.md`), and prose cleanup (`references/prose.md`), while yielding to user instructions, any active personal author-voice skill, and venue guidelines.

- **`remote-runs`** *(CPU/GPU experiments on external servers such as Dantzig)*:
  - Prepare or launch with explicit resource caps:
    ```text
    /remote-runs Prepare a 4-worker, 1-thread-per-worker CPU timing run of scripts/bench.py on Dantzig. Do not launch until core availability is verified.
    ```
  - Monitor, stop safely, or retrieve completed outputs:
    ```text
    /remote-runs Check the active benchmark run on Dantzig and retrieve the verified result files once finished.
    ```

### GitHub issue → PR → release workflows

All `gh-*` workflows automatically follow `gh-workflow-conventions` (separate live-state preflight reads, verified write readbacks, current-head CI checks, and immutable existing PR/review history). You can also reference `/gh-workflow-conventions` directly before making standalone GitHub writes.

| Skill | Example prompt |
|-------|----------------|
| `gh-triage-issue` | `/gh-triage-issue https://github.com/ORG/REPO/issues/42 Reproduce this bug on main, keep a failing regression test, and post triage evidence.` |
| `gh-issue-to-pr` | `/gh-issue-to-pr Implement issues #42 and #43 as a focused draft PR and watch CI to completion.` |
| `explain-pr-to-me` | `/explain-pr-to-me https://github.com/ORG/REPO/pull/58 Explain what changed, current blockers, and open review threads.` *(read-only)* |
| `gh-review-pr` | `/gh-review-pr https://github.com/ORG/REPO/pull/58 Post a maintainer review of the current head.` |
| `gh-address-review-comments` | `/gh-address-review-comments 58 Fix the requested review items, push the updates, and reply in each thread.` |
| `gh-verify-review-resolution` | `/gh-verify-review-resolution 58 Verify whether each open review thread is addressed at the current head.` *(read-only unless posting is requested)* |
| `gh-merge-pr` | `/gh-merge-pr 58 Verify CI, reviews, and mergeability, merge into main, and observe post-merge workflows.` |
| `gh-julia-release` | `/gh-julia-release Publish v1.2.3 via the repository's documented release workflow and verify a fresh Pkg.add install.` |
| `gh-pages-deployment` | `/gh-pages-deployment Diagnose why the hosted docs site did not update after the last merge to main.` *(read-only unless settings changes are requested)* |

### Maintaining and syncing these skills

- **`apply-conversation-lessons`** *(local commits only on your `learnings/<user>` branch; never pushes)*:
  ```text
  /apply-conversation-lessons Fold durable workflow fixes from this session into the appropriate shared skill and validate them locally.
  ```
- **`submit-learnings`** *(safe sync, push personal branch, open/update PR, watch CI; never merges)*:
  ```text
  /submit-learnings
  ```
- **`sync-secquoia-skills`** *(pull merged `main`, back up and replay pending local learnings, refresh symlinks; never pushes)*:
  ```text
  /sync-secquoia-skills
  ```

## Installation and discovery

The installer requires Bash, Git, and Python 3.10 or newer. Use it from a POSIX shell
on Linux, macOS, or WSL:

```bash
git clone https://github.com/SECQUOIA/agent-skills.git ~/secquoia-agent-skills
cd ~/secquoia-agent-skills
./install.sh
```

A fresh installation uses `~/.agents/skills` for Codex,
`~/.claude/skills` for Claude Code, and `~/.gemini/config/skills` for Antigravity
(when `~/.gemini` exists or `--antigravity-hooks` is requested). The default
is to link skills, with one exception for T3 Code described below.
Start a fresh client session to pick them up.
Existing legacy installations remain supported; the installer selects the Codex
root in this order:

1. An explicit `--codex-skills-dir /path/to/skills`.
2. The single populated root among `~/.agents/skills` and the selected Codex home's
   `skills` directory, preserving an existing installation.
3. A custom Codex home's `skills` directory when `--codex-home` or `CODEX_HOME`
   selects a nondefault home.
4. `~/.agents/skills` for a fresh default installation.

Codex configuration and hooks stay in `CODEX_HOME` (default `~/.codex`), independently
of skill discovery. `--codex-home` overrides that setting. `--user-home /path` supplies
an isolated user root, including default config locations, without changing `HOME`.

To check an installation without changing it, run
`python3 -B scripts/manage_installation.py status` in this clone. Pass the same
discovery options used at installation. Add `--json` for per-skill results.
Exit 0 means the selected roots match the source, 1 signals drift, and 2 signals
an inspection error. Hook configuration is reported separately because it is
optional. Configuration alone cannot establish whether a client loaded a skill
or ran a hook. After changes, use **Restart agent session** in the T3 Code
[command palette](https://t3.codes/docs/composer).

```bash
./install.sh --copy                         # copy instead of symlinking
./install.sh --codex-skills-dir /path/to/skills
./install.sh --codex-home /path/to/codex-config
./install.sh --lit-email your.name@institution.edu   # optional polite-pool email for literature APIs
```

For the `literature` skill, scholarly API requests (`lit.py get`) read each user's polite-pool contact email from `LIT_CONTACT_EMAIL` or `~/.config/lit/contact-email` (written with mode `0600` by `--lit-email`), and never hardcode a shared email address. Optional Semantic Scholar API keys stay user-local in `~/.config/lit/semantic-scholar.key` (`chmod 600`).

The installer checks all selected destinations before replacing any skill. It
refuses foreign entries and duplicate Codex discovery roots. Inspect unmarked legacy
copies before moving them outside discovery; they are not automatically adopted.
To move an owned installation to another root, uninstall the old set before installing
at the new root. Preserve custom root flags when updating or uninstalling.

Owned copies have a source marker. Copies differing from the source are backed up
outside the discovery directory before replacement or removal. Foreign files,
foreign symlinks, and unmarked copies are preserved. The repository's pre-push guard
is installed when no different hook already exists.

When a source skill is removed, install and uninstall recognize only its exact
owned link or source marker. They remove owned dangling links and back up every
retired owned copy outside discovery; a missing source cannot establish whether
the copy contains local edits. Entries belonging to another clone remain untouched.
Installation checks current-source conflicts before pruning retired entries.

Run `python3 -B scripts/manage_installation.py status --json` with the installation's
discovery options to check links, owned copy contents and executable permissions.
`current` describes installed skills. `hook_parity` separately reports whether
configured handlers cover each client's expected events and matchers. These files
cannot establish trust, setting overrides in other scopes or live execution.
For a live check, run a scoped `gh pr view` in the client and inspect the matching
session's `hook_activity` before the turn ends. Normal stop processing can remove
those rows. No test comment is needed.

### Antigravity in T3 Code

When a T3 profile under `~/.t3/userdata/providers/antigravity/` links its
`config/skills` directory to the Antigravity installation, a second link from an
individual skill to the checkout can leave it visible in the catalog but
unreadable by the client. Run `./install.sh` to replace those owned links with
copies. The installer keeps T3's directory link and leaves the default Codex and
Claude installations linked. Run the same command after changing shared skills.
Status reports `needs_copy` for linked skills in this layout.

Each matching T3 profile has its own hook configuration. Check the `T3 hooks`
lines in `python3 -B scripts/manage_installation.py status` or the
`clients.Antigravity.t3_profiles` array in JSON. To opt in one profile,
substitute its printed configuration directory below. Keep any existing
discovery flags and use the desired hook mode.

```bash
./install.sh --antigravity-home "/path/to/profile/config" --antigravity-hooks=enforce
python3 -B scripts/manage_installation.py status
```

Start a fresh Antigravity session in T3. Have it open an installed skill from
the catalog and verify a scoped read as described above. See the
[T3 provider guide](https://t3.codes/docs/providers-antigravity) and
[Antigravity hook locations](https://antigravity.google/docs/hooks/).

## Optional encounter hooks

Hooks are a per-machine opt-in, separate from installing skills. Use `--hooks`
to configure Codex, Claude and the selected Antigravity home when active.
Other T3 profiles require separate opt-in. Client-specific flags select or
override one client.

```bash
./install.sh --hooks                        # audit mode across active clients
./install.sh --hooks=enforce                # optional enforcement across active clients
./install.sh --codex-hooks                  # single-client audit mode
./install.sh --claude-hooks
./install.sh --antigravity-hooks
./install.sh --codex-hooks=enforce          # single-client enforcement
./install.sh --claude-hooks=enforce
./install.sh --antigravity-hooks=enforce
```

Codex handlers live in the selected Codex home's `hooks.json`; Claude handlers live
in `~/.claude/settings.json`; Antigravity handlers live in `~/.gemini/config/hooks.json`.
Installation preserves unrelated hooks and settings,
backs up changed files, and is repeatable with the same arguments. Re-running
`./install.sh` without hook flags preserves existing hook files and prints a parity
note if owned hooks are enabled for only a subset of active clients. In Codex, review
and trust the definition through `/hooks`; restart client sessions as needed.
Generated commands retain the Python interpreter used during installation, with
interpreter and script paths quoted so spaces remain valid.

The guard checks two rules for recognized `gh` operations: a separate successful
live-state read before a write, and a matching readback afterward. Audit mode records
and reports missing checks. Enforcement denies recognized writes lacking an eligible
preflight and blocks a stop at most once per attempt. A failed or ambiguous write
remains pending until readback; a lifecycle boundary records outstanding work.

Only a successful read with explicit literal scope supplies evidence. For creation,
a scoped collection read supplies the preflight and an unambiguous result URL can
identify the new issue or PR. Response text is inspected transiently. The classifier
does not cover arbitrary HTTP clients, generated commands, or every shell wrapper;
its flags are workflow observations, not a security boundary or model failure rate.

The same handlers also collect separate audit-only observations of recognized
`gh` mutations and literal `git push` attempts. These do not assess publication
authority or add blocking, even in enforce mode. See the
[worker publication audit](skills/apply-conversation-lessons/references/worker-publication-audit.md)
for role provenance, coverage, and the `report --remote-write-audit --json` view.

## Encounter evidence and model comparisons

The SQLite ledger defaults to
`~/.local/state/secquoia-agent-skills/encounters.sqlite3`, or the corresponding
`$XDG_STATE_HOME/secquoia-agent-skills/` directory. Rule-and-target episodes deduplicate
retries and agent/model switches over a rolling 24-hour window. Each newly recorded
observation retains its own outcome, skill revision, event, and agent.

Optional runtime labels are `model`, `reasoning_effort`, `client_version`, and
`harness_version`. Hooks accept explicit top-level labels, including `model_slug`;
missing or invalid labels stay null. A manual `record` command also accepts
`--model`, `--reasoning-effort`, `--client-version`, and `--harness-version`. Supply
observed labels only; do not infer them from a default configuration.

From the repository:

```bash
python3 -B skills/apply-conversation-lessons/scripts/encounter_ledger.py report --json
```

Reports retain episode totals and add `runtime_observations` grouped by recorded
context. Cohorts can share episodes, and a boundary event's model is the observer,
not necessarily the writer. Legacy attempts have no reconstructed attribution or
per-attempt outcome; they appear as `unattributed_legacy_observations`. Reports include
all observations belonging to episodes active in the selected window.

Target-resolution diagnostics are separate from tracked-target violations.
`unresolved_target_episodes` includes dynamic or unsupported identities that cannot
establish an exact preflight/readback match; these do not count toward the lesson
threshold. `eligible_for_lessons` records whether tracked violations meet that
threshold. `legacy_inferred_target_episodes` explicitly identifies classification
inferred from old stored labels. Raw history is retained. Enforcement remains
conservative and can deny an unsupported request shape; an unresolved diagnostic
does not prove the agent omitted a read. File-backed and provably literal inline
GraphQL can use bound node identity; interpolated or multi-target queries remain
unresolved rather than authorizing a guessed target.

Hooks do not persist prompts, transcripts, command bodies, or raw lifecycle IDs.
Transient identifiers are hashed and pruned after 30 days. Runtime parsing accepts
bounded identifier labels, ignoring nested metadata and tool output. Keep manual
workflow labels and `--detail` limited to abstract task information. Local ledgers,
hook configuration, and their backups must not enter shared commits.

See [evidence guidance](skills/apply-conversation-lessons/references/evidence.md)
for interpreting classifier flags, and [evaluations](evals/README.md) for controlled
comparisons. Passing script tests or shortening instructions does not establish
better model behavior.

## Updating and removing

Use `sync-secquoia-skills` to update the managed clone and refresh installed skills.
Its [safe synchronization procedure](skills/sync-secquoia-skills/references/branch-sync.md)
protects committed learnings before replay and requires a clean working tree.
Symlinks follow source changes; rerun `./install.sh` when skills are added or removed.
After source changes, run `./install.sh` for automatic T3 copies or
`./install.sh --copy` if all clients use copies. Keep the same root flags.
The installer reconciles added and retired owned entries.
Start a fresh session if the client has not refreshed its skill catalog.

Updating a symlinked hook runner also updates the implementation used by existing
handlers. Sync does not change hook configuration or opt anyone into hooks. Review
configuration changes separately rather than assuming every client reloads them.

```bash
./uninstall.sh                             # preserve foreign entries and changed copies
./uninstall.sh --codex-skills-dir /path/to/skills
```

Uninstall removes this checkout's owned skill entries and hook handlers associated
with its source or currently owned installed scripts, including those in T3
profiles that share the removed runner. It preserves hooks belonging
to another checkout and retains the local encounter history. See
[CONTRIBUTING.md](CONTRIBUTING.md) before changing shared skills.

The [refresh review notes](review-notes/2026-10-skill-refresh.md) record retained,
relocated, and corrected contracts, plus the limits of the evaluation evidence.
