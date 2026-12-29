---
name: paper-writing
description: Standards for scientific papers. Use whenever writing, editing, or reviewing a paper, preprint, thesis chapter, or any part of one (title, abstract, section, caption, LaTeX source), including turning results, code, or notes into a paper.
license: MIT
metadata:
  author: David E. Bernal Neira <dbernaln@purdue.edu>
  source: Adapted with permission from Sergey Gusev (https://github.com/sergey-gusev94/skills)
---

# Writing scientific papers

Write for the readers of the target venue. Assume that they know the standard concepts of the field and that they have not seen the code, the experiments, or this conversation. Many of them read only the title, the abstract, the figures and tables with their captions, the introduction, and the conclusions, so these parts must make the contribution clear. Adapted with permission from [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills).

Language models tend to write general sentences that sound important and contain few facts. An agent that did the research itself also tends to describe the project, meaning what it tried, fixed, and checked, when the reader needs the results. An agent that has to shorten a text tends to keep every fact and pack the facts into fewer words, so that the reader has to unpack each sentence. The instructions below are written to prevent these three problems.

## Instructions, venue, and scope of the work

The user's instructions and any active personal or author-voice skill come first. The author guidelines of the target venue come second, and the conventions of the existing manuscript come third. This skill gives the shared defaults for what they leave open.

Before you draft, read the author guidelines of the venue. If you can, also read a few recent papers from the venue or earlier papers by the same authors. Follow their conventions for the order of sections, the length of the abstract, voice, tense, and citation style.

Do the amount of work that the user asked for. If the user asks for a local edit, change only what the request needs. Keep the terms, the notation, the voice, and the references of the existing text, and leave clear sentences unchanged. If you find a scientific problem outside the request, tell the user about it. Do not correct it without telling the user. A correction from the user usually shows a pattern: apply it to everything that you write afterwards, and check the rest of the text for the same pattern. Fix the other instances if you wrote them or if the user asked for it, and say where they were; otherwise list them.

## Decide what the paper argues before you write

Before you draft or reorganize a paper, answer the following questions. The answers are for your own use and are not text for the paper.

- What does the paper contribute? State the central contribution in one or two sentences. Then state the claims that make it up. There is no fixed number of claims. Use as many as the paper needs and supports. A referee must be able to check each claim, for example "we prove X under assumption Y" or "the method solves 38 of the 40 instances and the baseline solves 29". If the contribution is a framework, a data set, a benchmark, or software, state what it provides that existing ones do not provide, and what evidence shows that it is useful. Do not list activities, routine checks, or minor observations as contributions, and do not split one result into several items, because a long list of small items hides the central contribution.
- What problem does the paper address, and what is missing in the existing work? State what is unknown or cannot be done today, and why the readers of this venue care about it.
- Which existing work is closest, and what is new compared with it? Name the papers that a referee would think of first. For each one, state what it did and how this paper differs from it.
- What evidence supports each claim? Name the theorem, experiment, figure, or table.
- Under which conditions do the claims hold? List the assumptions, the cases that were tested, and the cases in which the method fails or performs worse than a baseline.
- What should a reader know or do differently after reading? State this consequence in one sentence. The abstract, introduction, discussion, and final sentence of the paper deliver it.

Before drafting a new paper or major revision, outline by purpose: write one line per substantive section stating the question it answers and its consequence for the central argument, one line per planned paragraph stating its job in that section, a display inventory (`Claim x Display`, verifying visual Figure 1 and zero overlap across figures and tables), and a back-matter map pairing every planned appendix or supplementary section with its main-body citation. Remove, combine, or relocate any paragraph, display, or section whose job you cannot state. Each substantive section ends on its supported consequence for the central claim, distinct from an empty significance clause.

If the available material does not answer one of these questions, search the literature or ask the user. Do not invent an answer. If the evidence supports only a narrower claim, state the narrower claim. If the evidence supports no version of the claim, leave the claim out. In both cases, tell the user what is missing.

## What belongs in the paper and what belongs in the repository

### Present the method and the results in their final form

Describe the method as it is now and the results as they are now. Put the material in the order that makes the argument easy to follow. This order usually differs from the order in which the work was done. Leave out earlier versions of the method, bugs that were found and fixed, approaches that were abandoned, runs that were repeated after a fix, and the order of the attempts.

Include a failed approach only when its failure is a result that a reader can use, for example when it shows why an obvious method does not work. Report it as a result, with its evidence.

For example, this sentence reports project history: "We first used a fixed step size, found that the iteration diverged on three instances, and then added a line search, which fixed the problem." This version gives the reader the same information in final form: "The method uses a line search. With a fixed step size, the iteration diverges on three of the test instances."

### Keep details of the repository and the working environment out of the paper

Do not put the following in the paper: commit hashes, checksums, file paths, names of scripts or functions, run identifiers, excerpts of logs, numbers of tests, file sizes, shell commands, and details of the machine setup that do not affect the results. The reader does not need them, and they belong in the repository. The exception is an item that is itself a subject of the paper, such as the interface of a software package that the paper presents.

The paper needs one statement about the availability of code and data. The statement says what is available, gives the link to the repository, names the license, and states any restriction on access. One link is normally enough. Add a release tag, an archive DOI, or one commit identifier only if the venue requires it or if exact reproduction depends on it. Instructions for installing and running the code belong in the README of the repository. The statement can be one sentence: "The code and the data that reproduce all results are available at [repository link] under the [name] license."

Some details of the setup affect the results, and these do belong in the paper: the versions of the software and the solvers, the hardware, the time limits, the tolerances, the random seeds, and the number of repetitions. State them once, in the description of the experimental setup.

### Report scientific evidence and leave out development checks

Passing tests, code review, and runs that were repeated to confirm a fix are part of development. They give you confidence that the implementation is correct. Do not report them as results or as contributions. Unless implementation acceleration is itself a central claim of the paper, keep compiled-language engineering motivation (such as porting a hot loop from Python to C, writing plain "C" unless a specific standard dialect matters) to one or two sentences and omit full interpreted-versus-compiled speedup comparison tables from the main body.

Validation that supports a scientific claim is evidence, and it belongs in the paper. Examples are a convergence study, a comparison with a known solution, a calibration, and an independent certificate of optimality.

### Separate main body, appendix, supplementary material, and archive

When the text has to become shorter, remove whole facts. Move them to a table, an appendix, an online supplement, or the repository, or delete them. Do not keep every fact and pack the facts into fewer words. One fact that is stated in full helps the reader more than four facts in parentheses and in clauses joined by semicolons. The facts that change what a result means stay in the paper.

Allocate material deliberately across four tiers, subject to the target venue's rules:

- **Main body:** everything needed to evaluate each claim, including the problem, novelty, essential assumptions, core algorithms, headline evidence, and failures that change what a result means.
- **In-paper appendix:** supporting proofs, derivations, technical lemmas, and implementation arguments a referee checks while reading.
- **Online supplement:** per-instance tables, extended ablations, sensitivity studies, and secondary protocols, ordered to mirror the main text and written to stand on its own (defining all symbols and abbreviations).
- **Code and data archive:** executable code, raw traces, dataset manifests, and reproduction scripts, referenced through the availability statement.

Check venue limits before moving material (for example, some journals cap in-paper appendices or prohibit proofs and code in online supplements). Short or self-contained papers do not need to manufacture an appendix or supplement; include each tier only when it serves a clear reader need. Whenever an appendix or online supplement is included, cite every appendix section and every supplementary section, table, or figure explicitly from the main body at the point of need, accompanied by a brief statement of what the reader will find there.

### Use terms that the reader knows

During the work you gave names to variables, branches, experiments, and variants of the method. The reader does not know these names. Replace each one with the established term of the field or with a short description. If the paper introduces a concept that needs a new name, define the name in a full sentence where it first appears, and then use exactly that name. Do not join words with hyphens to form a new label and then use the label as if it were a standard term. Do not borrow domain-specific jargon from another field for standard experimental units (for example, do not call benchmarked solver configurations "arms" from clinical trials or multi-armed bandits, especially when the paper also includes actual treatment and control arms; use the venue's standard terms such as "configurations", "methods", "variants", or "settings"). The same applies to labels in figures and tables, to terms that already mean something else to the readers, and to specialist terms when the paper addresses more than one field.

### Mark missing information and never guess it

Never guess a value, a result, or a reference. In a working draft, mark missing information with a visible note, such as a `\todo{}` or `\pending{}` command, that nobody can mistake for text of the paper, and configure clean submission builds to fail with an error if any unresolved missing-information marker remains. List every note in your message to the user. A note marks missing information and nothing else; put questions, reminders, and advice for the authors in your message to the user. A finished manuscript contains no such notes, no remarks to the authors, and no text addressed to a chat user; if working comments or review resolution trails live as LaTeX comments (`% \<author>{...}` paired with `% Addressed:` / `% Pending:` / `% Decision needed:` / `% Declined:`) during coauthor revisions, compile and hand off a marked-up review PDF alongside the clean PDF for follow-up human review rounds (using [build_review_pdf.py](scripts/build_review_pdf.py) from the single canonical source without duplicating `main.tex`), and strip both review comments and review macros from external source archives (such as arXiv uploads) before submission.

## Scope, limitations, and disclosures

Agents often add statements about what the paper does not claim, what is not a contribution, what a result does not establish, and what was not attempted. These statements take space from the results and make the results hard to find. The following rules keep the information that the reader needs and remove the rest.

State the scope of a claim as part of the claim, in positive form. The conditions under which a claim holds belong to the claim, so give them wherever the claim appears, including the abstract. Write "for convex problems, the method converges at a linear rate" or "we tested the method on the 40 instances that have at most 50 variables". Do not add a separate sentence such as "we do not claim convergence for nonconvex problems" or "we do not claim that the method scales to larger instances".

If a claim is stronger than its evidence, replace it with the claim that the evidence supports. Do not keep the strong claim and attach a disclaimer to it.

Discuss each limitation once. A limitation belongs in the paper if a reader needs it to use or interpret the results. Explain it concretely in the place where the venue expects limitations. Do not repeat the discussion in the abstract, the introduction, the results, and the conclusion.

A limitation names the result that it affects and says how it changes what the result means. A proposal for future work says what the step would show that the present work does not show, and what it would cost. Leave out proposals that any reader would think of.

Report the facts that change what a result means. State plainly when the results cover only a subset of the data, when instances were excluded, when a setting was chosen after the results were seen, when the data are synthetic, and when an example is illustrative or reconstructed rather than verbatim. Report the failures, the time-outs, and the cases in which a baseline performs better. State each fact once, where the result is reported. These facts stay in the paper even though the project history is left out.

Leave out the following:

- sentences that say what the paper does not claim or what it is not
- lists of things that are not contributions
- answers to objections that nobody has raised
- qualifiers on statements that the evidence fully supports
- comments on how the text was written, revised, or checked

Use this test for a sentence that says what the paper does not do or does not show. Keep the sentence if a reader would otherwise draw a wrong conclusion that matters, for example that the results cover a case that was excluded. Delete it in all other cases.

Text that announces the paper, such as a blog post, a social media post, or an email to colleagues, gives the contribution and the headline results with their conditions, and links to the paper. It does not list the limitations or threats to validity. The paper discusses each limitation once, and an announcement that repeats them invites readers to debate points that the paper already answers.

## Claims, citations, and numbers

### Citations

Search the literature before you write about it. Search for the closest existing work with the terms of the field and their synonyms. Follow the references of the papers that you find, and look at the papers that cite them. The paper should cite the closest existing work, the standard baselines, recent results, and the source of every method, data set, benchmark, and software package that it uses. Store fetched and user-supplied reference PDFs in a gitignored project-local knowledge base via the sibling [literature](../literature/SKILL.md) skill (`literature/` and `literature/inbox/`), keep reference archives out of Git, and give the user a complete numbered list with DOIs and landing links for any paywalled sources that automated open-access retrieval cannot fetch.

Open every source that you add or change in the reference list, and cite it only for a statement that it makes. Copy the bibliographic data from the publisher's page, the DOI record, or the arXiv record, and verify aggregator-generated BibTeX against page 1 of the PDF when available. Do not write a reference from memory, because references written from memory often have wrong authors, years, or venues, and some of them do not exist. Never invent a reference. Venues reject papers that contain fabricated references, and arXiv can suspend their authors. If you cannot verify a reference that you want to add, leave it out and tell the user. If a reference that is already in the manuscript looks wrong, report it to the user and do not delete it yourself.

Compare the paper directly with the closest existing work. State what each of these works did and how this paper differs from it. Cite a background source for the statement that it supports, without a comparison. State which parts of the method are standard and which are new. When a composite method combines your own search or evaluation engine with an adopted external subroutine (such as a direction generator or initializer from prior work), credit that subroutine at the stage where it runs and name the composite method accurately; do not label the entire method or its results solely by the external subroutine's name. Whenever invoking or restating an external theorem, proposition, lemma, corollary, or reduction rule, present it explicitly as prior work (not a new result of this paper) and attach a verified pinpoint citation using `\cite[Theorem~X]{source}` (or `\cite[Proposition~X]{source}`, `\cite[Corollary~X]{source}`, `\cite[Section~X]{source}`), verifying the exact number in the cited published edition before writing it (do not transfer theorem, lemma, or section numbers from an arXiv preprint into a journal or book-chapter citation without checking the published PDF or marking the check pending, because journals and edited volumes routinely renumber or prefix results).

### Novelty

The paper must say explicitly what is new. State it in the introduction, together with the contributions, and in the abstract. A reader should not have to work out the novelty from the related work.

State the novelty as a specific difference from the closest existing work. Name what is new, for example a method, a result, a guarantee, an application, or a data set, and name the work that it differs from. For example: "The methods in [3, 7] require linear constraints. Our method handles quadratic constraints and keeps the same convergence guarantee."

If the paper is the first to do something, say so. Write this claim narrowly, so that it names the exact property and the exact class of problems: "To the best of our knowledge, this is the first method that solves [class of problems] with [property]." Use "to the best of our knowledge" in such a claim, because no search covers all of the literature. Use the phrase once for each claim of this kind, and do not attach it to other statements.

Claim that the paper is the first only after you have searched for that specific claim, or when the user states it. A referee who knows an earlier work with the same property will reject the claim and may then doubt the other claims of the paper. If you could not search well enough, state the difference from the closest work that you know, and ask the user in your message to confirm the claim before it goes into the paper.

### The strength of claims

State what the evidence shows, with its conditions. If something is uncertain, say once, at the claim, what is uncertain. Use that statement in place of stacked qualifiers such as "may potentially suggest". Do not add "may", "might", or "potentially" to a statement that the evidence fully supports.

Do not use words that praise the work or the topic, such as "significant", "powerful", "comprehensive", "crucial", and "remarkable". State the result that would justify the word. A word with a technical meaning, such as "statistically significant", is an exception.

Descriptive words about the method and the work are claims as well. Modifiers such as "automated", "independent", or "exhaustive", quantifiers such as "every" or "only", lists that read as complete, and stated causes can each be false. Check them against what was done, as you check a number. Keep apart what the method requires, what was done in practice, and what the authors recommend. If you do not know the cause of an outcome, state the facts without a causal word.

### Numbers

Trace every reported number to its data or to its source. If a source disagrees with a result the author asked to preserve, retain the reported value and flag the discrepancy separately for the author. Distinguish a feasible incumbent at a time limit from a proven optimum. Recompute derived quantities such as percentages and speedups. The same quantity must have the same value in the abstract, the text, the tables, and the captions, apart from rounding. Use the tables’ verified data or macros for numbers in figure sources, plotting scripts, and generator CLI defaults, and on each rerun or version bump cross-check figure sources, loaded macro and data files, bibliography version DOIs, supplementary graphics, and the data archive cited in the availability statement. When breaking a cohort into category counts across multiple modes or repositories, assign each unit one canonical record and check that disjoint sub-counts sum to the parent total; on each rerun, also re-verify concrete named example instances and footnote exceptions against the live data rather than carrying them forward from prior text.

Put in a sentence only the numbers that the reader needs in order to accept its claim, normally one or two. The other numbers belong in a table, and the text says what the table shows rather than reading it out. Do not repeat a count, a limit, or a setting each time its subject returns.

## The parts of a paper

The venue decides the names of the sections, their order, and their format. The list below gives the task of each part. Adapt it to the kind of paper, because a theory paper, a methods paper, and a software paper differ.

- The title names the contribution in words that a reader would search for.
- The abstract gives broad context, closer background, the specific gap in one sentence, an explicit main-result pivot, the quantitative comparison with the conditions under which it holds, and the general consequence for the reader. The *Nature* summary paragraph provides a clear default arc; adapt its length and detail to the target venue's word cap by merging background moves or dropping optional broader perspective before sacrificing the gap, main result, or consequence. Open with the field or problem (not a disconnected narrow example), avoid undefined abbreviations and references to the body, and never end on a concession or bare statistic. For short conference abstracts, keep the prose readable and scholarly without decimal clutter or promotional marketing language, refer to commercial solvers generically (do not name a commercial solver brand in an abstract), and name concrete application domains when mentioning them (do not write an uninformative bare count such as "four applications" without naming them).
- The introduction goes from the problem to the gap and then to the contribution, and it states the main result. It states the contributions and what is new in them explicitly, as a list or as a paragraph, whichever the venue uses. For each contribution it says what the paper establishes or provides, and then names the section, theorem, or table that supports it. A list of what each section contains is an outline and states no contribution. It also relates the paper to the closest existing work, even if a longer discussion comes later. If the closest alternative ties on the headline measure, identify what both methods achieve and explain which decision, guarantee, or cost still differs. Attribute any shared benefit to the step that produces it.
- The related work is organized by idea. It compares approaches by their assumptions, methods, guarantees, and evidence. A series of one-sentence summaries of papers is not a comparison.
- The method section describes the final method precisely enough that a reader can implement it. A theory section gives the argument precisely enough that a reader can check it. Write out the explicit optimization problem or governing formulation for every compared method, define every term and symbol before first use, verify that acronyms match their spelled-out words and that prose symbols match displayed equations, and give the intuition or a small example before the general case. Wherever the paper names a method or a component, it says what the component acts on and what it does before it reports how it performs, and states which behavior is new in this paper and how the component relates to the others.
- The results are organized by claim or by research question. Each paragraph states a finding, gives the evidence, and says what the finding means for the claim. When the results are aggregate numbers, also show a concrete instance, and say what it illustrates.
- Each figure and table has one distinct job in the argument, supports a claim or explains the method, and is cited where needed without duplicating numbers already shown in another display (a synthesis table cites displays without copying their numbers). In methods or computational papers, include an early visual overview Figure 1 accompanying the introduction (landing on page 1 or 2) that connects the problem, method, and outcome. A small worked transformation can serve as the overview when it shows the central decision and its consequence. For a multi-stage overview, use visual micro-figurines and clickable section or display links where LaTeX permits. See the [overview figure guide](references/overview-figure.md) for the modular TikZ card-and-tier layout, dual-mode standalone/manuscript source pattern, Okabe-Ito palette, and visual verification checklist. Use colorblind-safe palettes paired with distinct line styles or markers, shade infeasible operating regions where constraints bound performance, and keep paired panel axes matched unless differences obscure a curve. Label the axes, rows, columns, and categories in words where space allows, so that the caption has little to define. The caption says what the figure shows and what the reader should conclude from it, and defines what the labels leave open, so that a reader understands the figure without the body text. The setup and the discussion belong in the text. Combine tables that present the same data in several ways.
- The discussion interprets findings across experiments, explains mechanisms and conflicting results, compares outcomes with prior work, translates empirical boundaries into practical guidance, and states limitations once.
- The conclusion states what a reader can now do or now knows under the demonstrated conditions, identifies bottleneck-driven open questions worth their cost, and closes with a strong takeaway sentence. It does not repeat the abstract or introduce new tables. Give discussion and conclusions separate sections whenever a paper spans multiple experimental regimes that need cross-cutting synthesis; combine them in short notes or when the venue template requires it.

The central contribution appears in the title, the abstract, the introduction, and the conclusion. Apart from that, do not repeat material. Give each topic space according to its weight in the argument. State a secondary result or a safeguard once, because a reader takes a topic that returns in every section for a main claim. Define each term once in the body, at its first use in the printed reading order. When a venue places Methods after Results, define each central object, variant distinction, and governing diagnostic formula (or plain-language operational meaning when a formula is deferred) at first use in Results so a reader can interpret every finding and displayed bound without flipping to Methods or the supplement, then cross-reference those definitions from Methods instead of duplicating them; re-audit every first use after converting between Preliminaries-first and Results-first order. The abstract, the captions, and the statements of theorems repeat the definitions and conditions that they need, because readers read them separately. Do not begin a section with a summary of an earlier section. Do not add sections, lists of future work, or closing paragraphs that the content does not need.

## Sentences and paragraphs

A reader should understand each sentence on the first reading. Use common words and the established terms of the field, and use the same term for the same thing in the whole paper. Give each paragraph one point, connect it to the text before it, and give most sentences one main idea. Write full sentences, and keep the words that connect ideas, such as "because" and "although". Use literal statements, and start with the content. Do not use em dashes. Format the text as a paper, with paragraphs, numbered sections, equations, figures, and tables.

Read [prose rules](references/prose.md) before you draft or edit prose. It gives these rules in full, with examples.

## Revise in passes

Revise for one kind of problem at a time, in this order.

1. Argument and skim spine. First read only the title, the abstract, every figure and table with its caption, and the conclusions, without the intervening prose. Confirm that a reader following this spine alone can state the question, what was done, the main quantitative trade-offs, and what the results establish. Then read the first sentence of each paragraph and verify that every claim in the abstract and introduction has supporting evidence, that no two displays duplicate the same result, and that every appendix and supplementary section is cited from the main text.
2. Evidence. Compare each number with its source and each added citation with the work it cites. Check descriptions of the method and the work, including modifiers, "every" and "only", stated causes, and process diagrams. For algorithms and experiments, apply the [implementation and results checks](references/math-and-experiments.md). Check that the text cites every figure, table, appendix section and supplementary section. Verify that each cited item, including any data archive, supplies the promised evidence. Test claims of complete coverage against the full list of cases.
   - Trace each correction through the abstract, conclusions, captions, included text, generators, supplement and every rendered version. Check that the same conditions still lead to the same recommendation, even where the numbers agree.
   - For LaTeX, run `python3 scripts/audit_latex.py --mode working <main.tex>` with `--supplement <file.tex>` for each separate supplement. Follow [artifact verification](../gh-workflow-conventions/references/artifact-verification.md) to force a rebuild and visually compare each figure with its caption.
   - Where compilation is possible, fix undefined references and citations. Build with the target venue’s actual class and bibliography style using thin wrappers around a single canonical abstract and body. Check for macro conflicts, duplicate DOI prefixes, bibliography formatting and line overflows. Inspect the rendered pages for legibility, placement near first citation and a clear return to the text after floats. Open each link you added and check its destination.
3. Reader. Read the paper as a person who knows the field and knows nothing about the project. For each paragraph, state its point in one plain sentence and verify that each section answers its "so what?" consequence. Check that the reader can tell what a method does, what is new, what was compared, and what changed. If the preferred method changes with the objective, constraints, or budget, check that the abstract and conclusion each tell the reader when the choice changes. Rewrite any paragraph that fails this test, even if it becomes longer. Audit every technical qualifier (such as "causal", "fallback", or "background problem"), acronym expansion, and displayed-equation symbol at first use, and verify that every performance number in the abstract, captions, and headline text appears beside its governing specification or comparator. Also look for names from the working session, missing steps, paragraphs that do not connect to the text before them, repeated explanations across sections, and statements about what the paper does not do. If a reader without context is available, ask that reader what the paper claims and what is new, and compare the answers with your own.
   - For an algorithm paper, stop before the proof. Can a reader trace a small input that distinguishes the method from a plausible alternative, predict the output, and say where the guarantee applies? If the trace breaks down, supply the missing step or assumption where the reader first needs it.
   - When Results precede Methods, read through Results without consulting Methods or the supplement. Verify that a reader can tell what each central quantity measures, how compared variants differ, and what every displayed or inline symbol denotes before interpreting the evidence, with no orphaned symbols left behind from a Preliminaries-first draft; move only missing definitions or governing relations forward and keep proofs, implementation details, and exhaustive catalogs in Methods or the supplement.
4. Prose. Read the list of patterns in [prose rules](references/prose.md) and edit the text against it once. To correct a pattern, rewrite the sentence so that it states its point. A synonym for the marked word does not correct the pattern. Do not lose evidence, numbers, citations, or necessary conditions when you edit for style. Before packaging external LaTeX sources (such as arXiv uploads), run `python3 scripts/audit_latex.py --mode submission <main.tex>` with the same supplement arguments to confirm that private review comments, active review macros or draft toggles (in preamble and body), and unresolved markers are stripped.
5. Branch and PR handoff. When revising a manuscript tracked in a Git repository, keep the revision on a dedicated feature branch (leaving any local reference drops untracked), stage only the verified manuscript sources, regenerated data/figure inputs, and build or provenance updates, and when publication is authorized push the branch and open or update a pull request summarizing the scientific, numerical, and build/audit verification changes (following [GitHub writes](../gh-workflow-conventions/references/github-writes.md) and checking repository CI on the pushed head via [CI and checks](../gh-workflow-conventions/references/ci-and-checks.md)). If scope is narrowed to local-only changes or publication has not been authorized, leave the verified commits on the branch and note that the PR is ready on confirmation.

A review by another agent tends to ask for more caveats, detail, and qualifiers. Add only what the reader needs.

When you finish, tell the user what you could not verify, what you assumed, and what information is still missing. Before a submission, check the venue's current policy on the disclosure of AI assistance, and tell the user what it requires.

## Reference files and scripts

- [prose rules](references/prose.md) gives the rules for sentences and paragraphs, and lists the habits of machine-written prose and how to correct them. Read it before you draft or edit prose, for the prose pass, and when you review a draft.
- [mathematical writing and computational experiments](references/math-and-experiments.md) gives conventions for mathematical writing and for reports of computational experiments. Read it when the paper has theorems, proofs, algorithms, or computational results.
- [overview figure guide](references/overview-figure.md) gives the modular TikZ card-and-tier architecture, micro-figurine conventions, Okabe-Ito palette, clickable `\hyperref` roadmap badges, dual-mode standalone/manuscript source structure, and visual inspection checklist for Figure 1.
- [audit_latex.py](scripts/audit_latex.py) checks LaTeX source coverage, display and section references, repository paths, revision identifiers, shard counts, em dashes, private review comments, active review macros or draft toggles, and unresolved markers, including common literal DOI and repository URL placeholders. Verify literal numbering in the rendered files and assess whether flagged build identifiers are needed for reproduction. Both count as findings even when justified.
- [check_coverage.py](scripts/check_coverage.py) compares reported sample sizes and verification counts with the [records behind each measure](references/math-and-experiments.md#counting-observations-and-checks).
- [compare_attainment.py](scripts/compare_attainment.py) checks when two cumulative target counts tie or change leadership and which hits fall after the reported cutoff. See the [input requirements](references/math-and-experiments.md#comparisons-of-solvers-and-optimization-algorithms).
- [build_review_pdf.py](scripts/build_review_pdf.py) stages a marked-up review source from a single canonical LaTeX manuscript (enabling active author macros and rendering archived `% \<author>{...}` comments paired with their disposition lines inline) and compiles the marked-up review PDF without duplicating `main.tex`.
