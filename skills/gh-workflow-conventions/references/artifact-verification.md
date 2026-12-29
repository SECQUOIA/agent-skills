# Generated and Rendered Artifact Verification

Use when the deliverable claims regeneration, output parity, published layout, or
artifact integrity. Inspect the artifact semantics; source correctness alone does
not prove a rendered/generated result is correct.

## Rebuild and compare

Materialize the exact candidate in a clean scratch checkout/archive. Verify required
inputs are tracked or explicitly supplied, then force the generator to run: archive
mtimes can cause `make`/`latexmk` to declare committed targets up to date, and stale
in-tree LaTeX outputs (`<stem>.aux`, regenerable `<stem>.bbl`) in the source working
directory can override `-outdir=` artifacts and silently emit stale citations with
zero warnings. Confirm it actually wrote the output. A generator with missing inputs
should fail before clobbering a committed artifact with empty/placeholder content.

For generators that recursively replace an output directory, validate the resolved
deletion target before any cleanup, including symlink aliases. Reject
repository/source roots and targets containing required inputs; establish that the
resolved directory is disposable task-owned output rather than trusting its
conventional name. Complete required-input checks before removal so failed
preflight preserves the previous artifact.

If a check archives `HEAD`, its pass covers that commit, not uncommitted candidate
artifacts. Use a scratch candidate commit or materialized candidate tree. Recheck
only after relevant artifact/source changes. For cross-platform numeric last-bit
differences, round at the presentation boundary to justified precision, not inside
shared scientific computation or by weakening the comparison arbitrarily.

Choose and report the equality layer:

- Deterministic output: whole-file byte identity, using supported deterministic
  timestamps/settings where appropriate.
- Archive formats with nondeterministic ZIP metadata: complete member inventory
  including duplicates and every member's uncompressed raw bytes, plus structural
  validation and relevant consumer/render checks. Call this member-byte identity.
- Intentional semantic comparisons: name exclusions/normalizations and inspect
  the affected visible output. Do not label a normalized comparison byte-identical.

Generated artifacts may include deliberate human edits absent from their generator.
Follow [change hygiene](change-hygiene.md) before rebuilding over them.

## Installable distributions

For release readiness or packaging changes, verify the built distribution rather
than relying on source tests, an editable install, or a successful build. Check
that archives contain the library code and required runtime resources; when both
a source archive and a binary distribution ship, build the latter from the former.
Install the artifact with its declared dependencies in a clean environment and
exercise representative imports and resource consumers outside the checkout.
Exclude checkout paths and editable import hooks, and verify imports resolve to
the installed artifact. Report the runtimes actually checked and any gaps before
publishing or claiming release readiness. Prefer a project CI guard for this
contract when packaging is the defect being fixed.

## Recipient-specific deliveries

For a delivery inventory, start from aggregate manifests or scoped summaries.
Avoid printing recipient-identifying filenames or records into tool logs when
summary evidence suffices. Read the selected private mapping or files needed for
identity checks and report only the necessary findings.

Verify personalized output sets against an authoritative recipient-to-record or
page-range mapping rather than inferring identity from ordering. Check that each
recipient receives only their intended material and approved common content,
including embedded or otherwise nonvisible content. Extract final archives and
check the receiving service's matching filenames and paths; keep staff-only identity
maps and audit records outside recipient bundles.

When delivering personalized results, reconcile recipient-visible current values
and status with the authoritative records and any accompanying import. If
historical versions are retained, identify the current authoritative result and
clearly mark earlier values as superseded without changing the preserved originals.

## Manuscript submission archives

For manuscript source uploads, extract each delivered archive outside the checkout
and build through the receiving service's expected master-file selection. For
multiple variants, verify that this selects the intended paper and that required
includes, bibliography files, and external-reference inputs are present. Check
supplied bibliography names and paths against what each consuming document/build
actually reads. Retain intended supplementary documents while keeping
primary-document selection unambiguous.
Compare the consumer-built PDF with the delivered target at the stated equality
layer. Compiling a hand-selected repository wrapper alone does not establish
upload readiness; disclose any receiving-service behavior that remains untested.

When a coauthor returns an externally edited or cleaned manuscript archive
(such as an Overleaf or arXiv export), diff its TeX sources and figures against
canonical repository `HEAD` before adopting it or deriving another venue's
upload; preserve deliberate human edits (for example, approved funding or
affiliation wording) without silently reverting recent repository fixes or
regenerated assets. When stripping review comments, draft toggles, or author
macros for an external source archive, scan and sanitize both the preamble
(including `\title`, `\author`, and macro definitions) and the document body
rather than only text after `\begin{document}`.

## Frozen research snapshots

Resolve whether a requested paper freeze means protecting a source/data snapshot
or archiving the repository; preserving a snapshot does not authorize stopping
ongoing maintenance. Pin historical and maintained revisions separately when both
are supplied. If the exact paper-producing revision or environment is unrecorded,
disclose that gap rather than labeling a plausible historical checkout as the
verified producing revision.

A rebuilt dataset can preserve every input model while changing solutions,
histories, bounds or status annotations. Before promoting it as a compatible
default or using it to refresh manuscript counts, reconcile the result populations
needed by that claim; verifying the new archive's checksum and matching input
model identities or counts alone is insufficient. Disclose missing or changed
evidence and preserve exact-version access to prior snapshots still needed for
experiments. Keep manuscript outputs tied to their producing dataset; do not
silently pool historical results into the replacement.

When copied configuration or dependency manifests are evidence rather than
active project inputs, store them under inert filenames or an archive wrapper
so repository scanners do not evaluate historical data as live configuration.
Preserve the original bytes, logical filenames and digests through an explicit
storage map, and verify the reconstructed original inventory. Keep real manifests
scanner-visible; do not rewrite frozen evidence or disable live checks to make
the evidence package pass.

Before publishing an immutable release, verify the live immutability policy that
will apply to this publication; an older immutable release does not establish
the current policy. Prepare all intended assets in a draft and verify its target
commit and uploaded asset digests against the validated artifacts. If the promised
protections are disabled, establish an authorized way to activate them for first
publication; do not publish mutable assets with a plan to lock them later.

Publish within the authorized scope, then read back server-side immutability and
intended tag protections before claiming a protected snapshot. When a temporary
policy change is authorized, record its prior state before changing it and restore
it after publication; verify the new release remains protected after restoration.
A tag or "frozen" label alone establishes neither protection. Correct immutable
artifacts through a new version rather than silently relabeling their provenance.

## Rendered contracts

For changed visual content, inspect relevant rendered pages/figures; a successful
build does not detect collisions, clipped labels, or wrong figure/caption pairings.
For an instructional diagram or generated illustration, turn the intended claim
into a short checklist of observable spatial or causal relationships: what must
be inside, connected, aligned, upstream/downstream, or current versus future.
Inspect every relationship at the final crop and delivery size, and compare with
the last accepted asset for invariants that were not meant to change. Reject or
regenerate a polished image when any listed relationship is wrong; corrected alt
text, captions, or speaker notes cannot make an incorrect visual accurate.
For unchanged-rendering claims, compare a baseline and candidate semantically and
visually rather than interpreting timestamp-only binary differences as regressions.
PDF layout claims require the actual class/fonts/spacing and ink bounds against the
page/margins, with visual inspection of borderline pages. OOXML edits require
package relationships/styles/sections as well as visible text; inherited cover
headers can affect body pages even when old members remain unchanged.

For a manual export with separate draft and delivery copies, name the exact
source path, its revision or digest, and the designated output path. Include
the directories when the copies share a filename. Before accepting the export,
check that the file at the designated path shows the current content and that
its cover and running headers match the intended delivery copy, where applicable.

When a native PDF export stalls, consider revising the last accepted tagged PDF
only when the authorized delivery permits a derived copy and the prior PDF can
be tied to the pre-edit master. Account for the entire master delta and map the
intended edits to rendered regions and semantic structure. Compare untouched
pages and preserved reading order, tags, links, and embedded content with the
prior rendition. Apply the publication content-leak checks below and record the
original export and subsequent edits in the handoff.

When concatenating or reordering PDFs for delivery, validate the final file's
internal link annotations, named destinations, and relevant bookmarks against
their intended output pages. Assembly can drop destinations or make duplicate
names resolve into another component. Check destination preservation and page
offsets; matching extracted text, page counts, or visible layout does not establish
working navigation. Scope this check to changed assembly or navigation.

Publication copies that intentionally omit material, such as blank student
notes, need a content-leak check beyond visible ink. Inspect extracted text,
accessibility descriptions/ActualText, and embedded or associated data such as
equation MathML. White or hidden source runs can still reveal answers. Preserve
the intended editable-master convention; sanitize only the authorized publication
artifact and verify that its visible layout remains intact.

For externally delivered or uploaded artifacts (PDF, OOXML `.docx`/`.xlsx`/`.pptx`,
or `.ipynb`), inspect and set document metadata to the intended human author and
title rather than leaving library defaults, generic placeholders, or internal
build tags exposed. Check both the PDF Info dictionary and XMP metadata stream
(overwriting or removing conflicting inherited XMP), both OOXML
`docProps/core.xml` and `docProps/app.xml`, and top-level notebook metadata on
the delivery copy without stripping required pins or tool fields from editable
repository masters. Verify the rewritten artifact still opens cleanly with intact
pages, formulas, or cells.

For README badge/link rendering defects, inspect GitHub's rendered anchors/images
and actual badge text. HTTP 200 is not proof of the intended label. If GitHub's
image proxy disagrees with the canonical image, check both before editing source;
a transient cache response is not a repository defect.

For documentation navigation, compare rendered internal URL fragments with the
target HTML's actual IDs or named anchors, preserving case and decoding URL escapes.
Markdown file-existence checks, successful builds and matching served bytes can
all pass while a section link is broken. Check release-bound manuals before their
source is frozen; check the deployed artifact again when claiming hosted navigation.
The read-only [HTML fragment checker](../scripts/check_html_fragments.py) checks
owned static HTML without fetching external sites:

```sh
python -B /absolute/skill/path/scripts/check_html_fragments.py /rendered/html \
  --base-url https://example.org/manual/
```

Use the directory URL corresponding to the rendered root. External targets,
non-HTML fragments and native text-only fragments are outside this check; dynamic
anchors and interactive navigation still need browser evidence. Report discovered
defects separately from successful deployment or byte comparisons.

Scientific values and comparisons use [scientific verification](scientific-verification.md).
Notebook output/provenance uses [notebook artifacts](notebook-artifacts.md). Build
package/font gaps use [environment troubleshooting](environment-troubleshooting.md).
