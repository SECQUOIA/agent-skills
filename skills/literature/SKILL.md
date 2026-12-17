---
name: literature
description: Maintain a project-local literature knowledge base by discovering relevant sources or adding identified papers, with deterministic deduplication, full-text extraction, page-level citation validation, and unretrieved-source tracking.
license: MIT
metadata:
  author: David E. Bernal Neira <dbernaln@purdue.edu>
  source: Adapted with permission from Sergey Gusev (https://github.com/sergey-gusev94/skills)
---

# Literature

Act as lead for the requested literature task, including when invoked as a subagent. You own its scope, adjudication, `lit.py`, verification, stopping, and answer. Use research rounds for discovery requests and the identified-literature path for supplied papers or files. These roles and stopping rules apply only to the literature task, not to the caller's broader research. Adapted with permission from [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills).

Never run two literature maintenance sessions on one repository concurrently. During ongoing research, route additions sequentially through one owner and serialize KB maintenance, including `check`, which regenerates shared indexes. `lit.py` serializes its own `dedup`, `ingest`, and `check` commands via `<kb>/.lock` (exiting 75 with `KB_BUSY` on `--lock-timeout`) and updates derived indexes atomically, but it does not coordinate concurrent manual edits to `paper.md`, `topics/`, or `runs/`—keep one maintenance owner. Unrelated research may continue while a batch is processed.

Invoke `<skill>/scripts/lit.py` by absolute path and execute it directly so its `uv` shebang provisions `pymupdf4llm` and `pyyaml`; avoid running `python lit.py` unless only non-PDF commands are needed. Keep run scratch files in a unique system-temp directory outside the project. The KB lives at `<project>/literature/`; create it with `lit.py init <project>` when absent. `init` adds `<project>/literature/` to `.gitignore`; stop on any privacy error and verify existing inbox files are ignored and untracked before adding sources.

This workflow works solo or with optional client-native read-only subagents. When delegating discovery lanes or reading batches, follow [delegation](../gh-workflow-conventions/references/delegation.md), [resource allocation](../gh-workflow-conventions/references/resource-allocation.md), and [runtime settings](../gh-workflow-conventions/references/runtime-settings.md). Give each child fresh context, repeat the direct-execution rule, and name `<kb>/README.md`, `<skill>/scripts/lit.py`, and every other input by absolute path. Do not kill slow subagents prematurely; let long-running retrieval/reading steps complete within your session budget.

Make every scholarly API request to OpenAlex, Crossref, arXiv, Europe PMC, or Semantic Scholar through `lit.py get '<url>'` (rather than raw `curl` to those hosts), or use installed scholarly-database skills when available in your client while still recording and verifying all ingested literature through `lit.py`. `lit.py get` enforces an HTTPS scholarly-host allowlist, paces requests, retries politely, attaches each user's configured polite-pool email from `LIT_CONTACT_EMAIL` or `~/.config/lit/contact-email` (configured via the installer's `--lit-email <email>` option), and supplies the optional Semantic Scholar key (`~/.config/lit/semantic-scholar.key`, with owner-only `0600` permissions) itself when present. Agents never read the key file or place API keys in URLs, files, or reports.

## Add identified literature

Accept papers identified by a user or another agent, with identifiers, links or absolute file paths, and reasons for inclusion. A delegated task must explicitly name this skill and supply the absolute skill, project, KB, and other input paths. Read the project documentation, `<kb>/README.md`, and `<kb>/scope.md` to assess relevance. Search only as needed to establish the supplied works' identities and find lawful full text; do not expand into discovery rounds.

The invoking agent performs ingestion and reading directly, without spawning researchers, readers, or a coordinator. Use the shared ingest, read, verify, promotion, and answer requirements below. Record the supplied candidates as `<run>/round-1/lane-1.jsonl` using the shared candidate schema; this directory is a batch record, not a search round. Split a large supplied set into sequential batches with distinct round numbers when needed.

Check for existing packages before adding or promoting them. Reuse a matching usable package; use the promotion path when a supplied source can fill a missing or unusable artifact. Finish when every supplied candidate has an outcome or an explicitly reported unresolved failure. Report the stopping reason as `supplied batch processed`, not saturation or a discovery cap. Missing sources remain recorded even when no copy is available. When delegated, return the report to the calling agent without stopping its broader task.

## Research rounds

Read the project documentation, `<kb>/README.md`, and `<kb>/scope.md`. Choose up to ten non-overlapping lanes (or run them sequentially in solo mode) covering concepts, methods, applications, negative results, benchmarks, adjacent fields, citation chains, grey literature, theses, and recency.

Each researcher in discovery rounds is read-only, must not delegate, and writes only `<run>/round-N/lane-K.jsonl` using the shared candidate schema below. It verifies that each `oa_url` is lawful full text, never bypasses access controls or CAPTCHAs, and returns a concise summary covering new candidates, known work, and gaps.

When Scite MCP tools are available, assign Scite to at most two lanes per round with a fixed call allowance totaling about 30 calls across the KB search. Never assume Scite is available; deduplicate before targeted calls. Attribute Smart Citation labels to Scite as its classification of a citing passage, not evidence that a claim is correct, and never reconstruct a paper through repeated excerpt queries. Never call ordering, purchasing, or collection-changing tools.

## Ingest and read

For both paths, each candidate JSON line uses `title`, `authors`, `year`, `venue`, `type`, `doi`, `arxiv`, `url`, `oa_url`, `relevance`, and `lane` when known; format authors as `Last, First and Last, First`. Verify that each `oa_url` is lawful full text and never bypass access controls.

Keep each round or supplied batch's lane, candidate, decision, and result JSONL files in `<run>/round-N/`. Run `lit.py dedup --kb <kb> --prefix <run-id>-R<N> --out <run>/round-N/candidates.jsonl <run>/round-N/lane-*.jsonl`, using a fresh candidate-ID prefix for each round or batch. Decide each candidate in `<run>/round-N/decisions.jsonl` as `{"id": "...", "accept": true|false, "reason": "..."}` with a project-specific reason. `in_kb` may be a title-only match, so accept it only for a verified promotion or when a second package is intended. Reject by default: relevance means the project would cite or use the work. The lead runs `lit.py ingest --kb <kb> --candidates <run>/round-N/candidates.jsonl --decisions <run>/round-N/decisions.jsonl --results <run>/round-N/results.jsonl`; there is no separate writer. Never reuse another round or batch's output paths or candidate-ID prefix. Ingest about 10–20 packages per reader; a batch above roughly 80–100 signals that it should be split or narrowed. `LIT_PYMUPDF_TIMEOUT` bounds the primary extraction attempt (default 300s); the `pdftotext` fallback has a 120s limit.

If deduplication flags `identifier_conflict`, verify the original lane records, separate publication versions with `relation` and correct the identifiers before rerunning. Keep the raw evidence. A promotion that deliberately corrects an identifier needs its verified old value in `previous_identifiers` (for example `{"doi":"10.1234/old"}`). Reconcile any edited material from the returned `previous_note` against the new source before marking it read.

Accept a clearly relevant work even when no open copy can be retrieved; ingest records an `access: none` metadata-only package. Bibliographic inclusion, full-text retrieval, and synthesis eligibility are distinct. Only `status: read` packages support `p.N` citations in `<kb>/topics/` and `<kb>/runs/`; a package's own `<kb>/papers/<slug>/paper.md` note may carry page locators while it is still `unread`.

For discovery rounds, read in parallel over disjoint lists of about 10–20 slugs (or sequentially in solo mode). For supplied batches, the lead reads the sources itself. In either case, read extracted `<kb>/papers/<slug>/fulltext.md` as the citation basis and treat `<kb>/papers/<slug>/original.*` as authoritative; verify important numbers, equations, and tables against the original. A delegated reader edits only its assigned package note files and returns one line per slug. Set `status: read` only when the KB README quality bar is met.

After notes exist, only the lead (or one designated synthesizer) edits `<kb>/topics/`, `<kb>/runs/`, and `<kb>/scope.md`.

## Verify and stop

After each round or supplied batch, `lit.py check <kb>` must exit 0 with `KB_CHECK=ok`. Confirm every accepted ID has a non-error result or an explicitly reported unresolved failure. Read 3–5 random new notes against `<kb>/papers/<slug>/fulltext.md`, or all new notes when fewer than three exist; when sampled notes fail the KB quality bar, repair or re-read them and withhold unsupported claims from synthesis until they pass. Report `UNREAD` and `READ_UNCITED`.

For discovery only, run round two unless round one yielded nothing. Stop when a round yields nothing the lead would cite; call this operational saturation under the recorded scope and cutoff, never proof of completeness. Stop after five rounds unless the user set another cap. If the round cap rather than saturation stops the run, report `capped` explicitly and offer a continuation round.

Before answering, copy every `<run>/round-N/` directory intact (all lane, candidate, decision, and result JSONL files) into `<kb>/runs/<run-id>/` using a unique run ID (such as `<date>-<question>` with a suffix when needed) so earlier records are preserved. Write the run account beside them at `<kb>/runs/<run-id>/run.md` and rerun `lit.py check <kb>` on the final synthesis before answering.

## User files

For inbox files or named paths, create candidates with absolute `file` paths. Match an existing `access: none` package by DOI found in the file, otherwise by title verified on the work's own title or copyright page (not publisher series frontmatter that lists other books). Merge chapter-split book downloads in reading order before ingesting, and split multi-chapter edited volumes into per-chapter PDFs before promoting distinct chapter slugs so `lit.py ingest` does not reject the second chapter as a duplicate source. When a supplied PDF is an image-only scan or embeds only publisher cover/footer text and local OCR fails or is unavailable, render its pages to images to read or transcribe them directly (optionally embedding a searchable text layer onto a copy in `inbox/` and re-promoting) so the supplied work is not bounced back as unretrieved; for multi-gigabyte raw dataset archives, ingest only the dataset documentation or metadata text. If a match is ambiguous or a supplied file proves to be a different work, leave the package unchanged and report the mismatch to the user (or caller when delegated) while continuing other supplied works. Add the confirmed match's `slug` for promotion, then use the same ingest, read, and check path.

When a later round or run finds a lawful open copy of an `access: none` package, promote it with a candidate carrying `slug` and `oa_url`; ingest records it as `access: open`. Replacing a package whose artifact already has extracted text requires `"replace": true`.

## Answer

Cite `[[slug]] p.N`. State packages added, unread count, topics changed, check result, discovery rounds or supplied batches processed, stopping reason, and caveats. For supplied batches, also return each candidate's outcome, resulting or existing slug, reading status, and any unresolved retrieval, extraction, or ingest issue.

End every run with a complete, deduplicated numbered list of all in-scope papers and other materials identified during the review whose source content remains unretrieved. Include every `access: none` work encountered across all rounds or supplied batches (including existing KB entries) and any accepted candidates with unresolved retrieval or ingest failures. For supplied batches, scope this list to the supplied works and their matching KB entries. Priority may determine ordering, never inclusion; do not truncate the list or omit lower-priority materials. Give each citation, DOI when available, best lawful landing link formatted as a clickable Markdown hyperlink (never wrapped in backticks; percent-encode parentheses in URL targets), and reason retrieval remains unresolved. Save the complete list in `<kb>/runs/<run-id>/run.md` and include it in the final answer. If nothing remains unretrieved, say so explicitly. In a direct user-facing run, ask whether the user can supply copies and point to `<kb>/inbox/` or another named path; when delegated, include that request in the report to the caller without blocking the caller's broader work.
