"""Tests for skills/paper-writing/scripts/audit_latex.py."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "paper-writing"
    / "scripts"
    / "audit_latex.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("paper_writing_audit_latex", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PaperWritingAuditTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def source(self, name: str, contents: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
        return path

    def test_nested_input_prefers_build_root_and_checks_generated_comments(self) -> None:
        main = self.source("main.tex", r"\include{sections/body}")
        self.source("sections/body.tex", r"\input{generated/table}\input{local}")
        self.source("sections/generated/table.tex", "Wrong file.")
        local = self.source("sections/local.tex", "Local fallback.")
        table = self.source("generated/table.tex", "Data.\n% \\alice{Private review note.}\n")
        audit = _load_module()
        self.assertIn(local, {p for p, _, _ in audit.expand_tex(main)})
        report = audit.audit_document(main, mode="submission")
        self.assertEqual(report["files_scanned"], 4)
        self.assertEqual(report["unresolved_inputs"], [])
        self.assertEqual(
            [(i["check"], i["file"], i["line"]) for i in report["issues"]],
            [("private_comment_in_submission", str(table), 2)],
        )

    def test_path_macros_follow_input_order_and_are_local_to_each_document(self) -> None:
        main = self.source("main.tex", r"""\newcommand{\Root}{data}
\input{sections/paths}\input{\Dir/a}
\renewcommand{\Dir}{other}\include{\Dir/b.tex}
% \input{missing}
""")
        self.source("sections/paths.tex", r"\newcommand{\Dir}{\Root/generated}")
        self.source("data/generated/a.tex", r"\input{\Dir/leaf.tex}")
        self.source("data/generated/leaf.tex", "First table.")
        self.source("other/b.tex", "Second table.")
        supplement = self.source("supplement.tex", r"\input{\Dir/b.tex}")
        report = _load_module().audit_document(main, supplement_paths=[supplement])
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["files_scanned"], 6)
        self.assertEqual(report["unresolved_inputs"], [
            {"file": str(supplement), "line": 1, "target": r"\Dir/b.tex"}
        ])

    def test_unresolved_inputs_are_visible_and_block_submission(self) -> None:
        main = self.source("main.tex", r"""\input{missing}
\include{\Unknown/table.tex}
\newcommand{\Loop}{\Loop}
\input{\Loop/x}
""")
        result = subprocess.run(
            [sys.executable, "-B", SCRIPT_PATH, "--mode", "submission", "--json", main],
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertFalse(report["ok"])
        self.assertEqual([i["target"] for i in report["unresolved_inputs"]],
                         ["missing", r"\Unknown/table.tex", r"\Loop/x"])
        self.assertEqual([(i["check"], i["line"]) for i in report["issues"]],
                         [("unresolved_input", n) for n in (1, 2, 4)])

    def test_repeated_child_reuses_current_definitions_and_cycles_block_submission(self) -> None:
        main = self.source("main.tex", r"""\newcommand{\Dir}{first}\input{template}
\renewcommand{\Dir}{second}\input{template}
""")
        self.source("template.tex", "\\input\n{\\Dir/entry}")
        self.source("first/entry.tex", "")
        cycle = self.source("second/entry.tex", r"\input{main}")
        report = _load_module().audit_document(main, mode="submission")
        self.assertEqual(report["files_scanned"], 4)
        self.assertEqual(report["unresolved_inputs"], [
            {"file": str(cycle), "line": 1, "target": "main"}
        ])

    def test_only_visible_hashes_in_prose_and_captions_are_flagged(self) -> None:
        main = self.source("main.tex", r"""\newcommand{\Revision}{aa99112}
\label{fig:fedbeef} See \ref{fig:fedbeef}.
% This comment mentions deadbeef.
\href{https://example.org/commit/deadbeef}{project} and \url{https://example.org/abcdef0}
See https://example.org/commit/ab987654 and DOI 10.1234/zenodo.12345678.
Version 12ab45 is short. The identifier abcdef0123456789abcdef0123456789abcdef012 is long.
\caption{Release \texttt{2FaB001} and tree \texttt{deadbeef}.}
\href{https://example.org/f00d123}{abcdef0123456789abcdef0123456789abcdef01}
\href{archive/
abc4567}{commit \texttt{1234567}} on 12345678 instances.
""")
        report = _load_module().audit_document(main)
        self.assertEqual([(i["check"], i["line"], i["detail"]) for i in report["issues"]], [
            ("commit_hash", 7, "2FaB001"),
            ("commit_hash", 7, "deadbeef"),
            ("commit_hash", 8, "abcdef0123456789abcdef0123456789abcdef01"),
            ("commit_hash", 10, "1234567"),
        ])

    def test_hex_doi_suffixes_leave_revisions_and_placeholders_visible(self) -> None:
        main = self.source("main.tex", r"""\begin{filecontents*}{refs.bib}
@article{example, doi = {10.1234/journal.1face00}}
\end{filecontents*}
See DOI 10.12345/abcdef0, commit \texttt{deadbeef} and build 1face00.
\doi{10.1234/series.ABC1234} and DOI: TBD.
Source 10.123/abcdef0 and revision 1234567.
""")
        audit = _load_module()
        for mode in ("working", "submission"):
            with self.subTest(mode=mode):
                report = audit.audit_document(main, mode=mode)
                self.assertEqual([(i["check"], i["line"], i["detail"]) for i in report["issues"]], [
                    ("commit_hash", 4, "deadbeef"),
                    ("build_identifier", 4, "1face00"),
                    ("unresolved_marker", 5, "DOI: TBD"),
                    ("commit_hash", 6, "abcdef0"),
                    ("commit_hash", 6, "1234567"),
                ])

    def test_repository_path_check_skips_typesetting_and_url_arguments(self) -> None:
        main = self.source("main.tex", r"""\input{data/traces}
\includegraphics[width=\linewidth]{results/figures/abcdef1.pdf}
\href{https://example.com/scripts/plot.py}{implementation}
The files are in \texttt{results/another\_study/output.csv}.
Inspect \texttt{src/analysis/load.jl}.
The input is \texttt{custom/traces.csv}.
""")
        self.source("data/traces.tex", "Results.")
        report = _load_module().audit_document(main)
        self.assertEqual([(i["check"], i["line"]) for i in report["issues"]],
                         [("repo_path", 4), ("repo_path", 5), ("repo_path", 6)])

    def test_supplement_gets_same_prose_checks_as_manuscript(self) -> None:
        main = self.source("main.tex", "Main.")
        supp = self.source("supplement.tex", r"""\input{generated/data}
% \texttt{scripts/private.py} 42 shards deadbeef
""")
        child = self.source("generated/data.tex", r"""\texttt{outputs/baselines/run.csv}
We launched 12 independent shards.
\caption{Revision \texttt{9ac4f00}.}
""")
        report = _load_module().audit_document(main, supplement_paths=[supp])
        self.assertEqual([(i["check"], i["file"], i["line"]) for i in report["issues"]], [
            ("repo_path", str(child), 1),
            ("shard_trivia", str(child), 2),
            ("commit_hash", str(child), 3),
        ])

    def test_plot_data_is_hidden_but_visible_plot_text_stays_in_scope(self) -> None:
        main = self.source("main.tex", r"""\pgfplotstableread[col sep=comma]
{data/abcdef0.csv}\samples
\begin{figure}
\addplot+[mark=*,legend entry={deadbeef}] table[x=t,y=y] {results/curve.csv};
\addplot3 coordinates {
  (1,2,3.123456e-05)
  (2,3,4.567890e+10)
};
\addplot table[row sep=\\]{x y\\1 abcdef0\\};
\addlegendentry{src/legend.py}
\node {8 shards};
\caption{Revision \texttt{d00d123} in \href{https://example.org/abc1234}{data/out.csv}.}
\end{figure}
""")
        report = _load_module().audit_document(main)
        self.assertEqual([(i["check"], i["line"], i["detail"]) for i in report["issues"]], [
            ("commit_hash", 4, "deadbeef"),
            ("repo_path", 10, "src/legend.py"),
            ("shard_trivia", 11, "8 shards"),
            ("repo_path", 12, "data/out.csv"),
            ("commit_hash", 12, "d00d123"),
        ])

    def test_publication_placeholders_block_both_modes_and_identify_each_field(self) -> None:
        main = self.source("main.tex", r"\input{sections/closing}")
        self.source("sections/closing.tex", r"\input{availability}")
        child = self.source("availability.tex", r"""Availability.
See \texttt{[PUBLIC\_REPO\_URL]} and \texttt{[ARCHIVE\_DOI\_PLACEHOLDER]}.
""")
        supp = self.source("supplement.tex", r"""See \href{
[DATASET_URL]}{the records}. % [REPO_URL]
\url{https://doi.org/10.1234/DOI_PLACEHOLDER}
""")
        for mode in ("working", "submission"):
            with self.subTest(mode=mode):
                run = subprocess.run(
                    [sys.executable, "-B", SCRIPT_PATH, "--json", "--mode", mode,
                     main, "--supplement", supp],
                    capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(run.returncode, 1, run.stderr)
                report = json.loads(run.stdout)
                self.assertEqual(report["unresolved_inputs"], [])
                self.assertEqual(
                    [(i["check"], i["file"], i["line"], i["detail"]) for i in report["issues"]],
                    [("unresolved_marker", str(child), 2, "[PUBLIC_REPO_URL]"),
                     ("unresolved_marker", str(child), 2, "[ARCHIVE_DOI_PLACEHOLDER]"),
                     ("unresolved_marker", str(supp), 2, "[DATASET_URL]"),
                     ("unresolved_marker", str(supp), 3, "DOI_PLACEHOLDER")],
                )

    def test_publication_fields_in_definitions_link_text_and_prose(self) -> None:
        main = self.source("main.tex", r"""\newcommand{\Archive}{[INSERT DOI HERE]}
The record is at \Archive.
\href{https://example.org/project}{<repository URL>}
DOI: TBD. Release \texttt{ARCHIVE\_DOI\_TBD}.
\url{https://doi.org/10.5281/zenodo.XXXXXXX}
\href{TBD}{code} and DOI: [TBD].
""")
        report = _load_module().audit_document(main)
        self.assertEqual([(i["line"], i["detail"]) for i in report["issues"]], [
            (1, "[INSERT DOI HERE]"), (3, "<repository URL>"), (4, "DOI: TBD"),
            (4, "ARCHIVE_DOI_TBD"), (5, "10.5281/zenodo.XXXXXXX"),
            (6, r"\href{TBD}"), (6, "DOI: [TBD]"),
        ])

    def test_publication_check_ignores_real_links_prose_keys_comments_and_plot_inputs(self) -> None:
        main = self.source("main.tex", r"""The repository URL and archive DOI identify the release.
The placeholder variable has units of time. An unrelated decision is pending.
\ead[url]{https://orcid.org/0000-0000-0000-0000}
\newcommand{\ArchiveURL}{https://example.org/placeholder}
\href{https://example.org/placeholder}{data} and \url{https://doi.org/10.5281/zenodo.1234567}.
\cite[DOI]{DOI_PLACEHOLDER} and \ref{tab:REPO_URL_TBD}. % [ARCHIVE_DOI]
\includegraphics{DOI_PLACEHOLDER.pdf}
\addplot table {x y \\ 1 DOI_PLACEHOLDER \\};
\input{DOI_PLACEHOLDER}
""")
        self.source("DOI_PLACEHOLDER.tex", "Data.")
        report = _load_module().audit_document(main, mode="submission")
        self.assertTrue(report["ok"], report["issues"])

    def test_scientific_values_identifiers_and_slash_notation_are_not_revisions_or_paths(self) -> None:
        main = self.source("main.tex", r"""The bounds are 0.123456e-03, .1234567E02 and 1234567e+10.
Grant ABC2024-123456A-B01 through ABC/XYZ/10.12345.
The log/ABC and log/DEF. \foreach \a/\b/\c in {2/-3/-.55} {}
See log/solver.txt, logs/trials and private/experiment/results.dat.
Version 2.1 (build \texttt{a123456}). Source tree \texttt{123456e}.
""")
        report = _load_module().audit_document(main)
        self.assertEqual([(i["check"], i["line"], i["detail"]) for i in report["issues"]], [
            ("repo_path", 4, "log/solver.txt"),
            ("repo_path", 4, "logs/trials"),
            ("repo_path", 4, "private/experiment/results.dat"),
            ("build_identifier", 5, "a123456"),
            ("commit_hash", 5, "123456e"),
        ])

    def test_local_reference_wrappers_follow_definitions_and_preserve_label_boundaries(self) -> None:
        self.source("commands.tex", r"""\newcommand{\crossref}[1]{%
  \ifcsname r@#1\endcsname\ref{#1}\else\ref{ext-#1}\fi}
\newcommand*{\nested}[1]{\textup{(\crossref{#1})}}
\newcommand{\unused}[1]{\ref{tab:unused}}
""")
        main = self.source("main.tex", r"""\input{commands}
See \crossref{tab:abc1234}, \nested{fig:overview}, \ref*{sec:results} and \hyperref[tab:other]{this table}.
\refresh{tab:unused}
\renewcommand{\crossref}[1]{\textit{#1}}
\crossref{tab:plain}
\appendix
\nested{tab:back}
""")
        supp = self.source("supp.tex", r"""\section{Results}\label{sec:results}
\begin{longtable}{lr}\label{tab:abc1234}\end{longtable}
\begin{figure}\label{fig:overview}\end{figure}
\begin{table}\label{tab:other}\end{table}
\begin{table}\label{tab:unused}\end{table}
\begin{table}\label{tab:plain}\end{table}
\begin{table}\label{tab:back}\end{table}
""")
        report = _load_module().audit_document(main, supplement_paths=[supp])
        self.assertEqual([(i["check"], i["line"]) for i in report["issues"]],
                         [("uncited_float", n) for n in (5, 6, 7)])

    def test_literal_numbers_require_verification_and_do_not_clear_supplement_labels(self) -> None:
        main = self.source("main.tex", r"""Sections~S1--S3 and Table S1. See \ref{tab:linked}.
\appendix
\section{Proof}\label{app:proof}
""")
        supp = self.source("supp.tex", r"""\section{Details}\label{sec:detail}
\captionof{table}{Data from \emph{all} cases.}
\label{tab:linked}
\captionof{table}[Short]{More cases.}\label{tab:other}
\begin{figure}\label{fig:missing}\end{figure}
\subsection{Context}\label{sec:context}
\ref{tab:other}
""")
        report = _load_module().audit_document(main, supplement_paths=[supp], mode="submission")
        self.assertFalse(report["ok"])
        self.assertEqual((report["float_labels"], report["back_section_labels"]), (3, 3))
        self.assertCountEqual([(i["check"], i["line"]) for i in report["issues"]], [
            ("unverified_reference", 1),
            ("uncited_back_matter_section", 3),
            ("unverified_reference", 4),
            ("uncited_float", 5),
            ("unverified_reference", 6),
        ])

    def test_nonprinting_references_do_not_clear_a_label_or_hide_a_marker(self) -> None:
        main = self.source("main.tex", r"""\newcommand{\note}[1]{\pending{#1}\ref{tab:missing}}
\newcommand{\linkto}[1]{\hyperref[#1]{more details}}
\linkto{fig:linked}
\addplot table {x y \\ 0 \ref{tab:missing} \\};
""")
        supp = self.source("supp.tex", r"""\captionof{figure}{Details.}\label{fig:linked}
\begin{table}\label{tab:missing}\end{table}
""")
        report = _load_module().audit_document(main, supplement_paths=[supp], mode="submission")
        self.assertEqual([(i["check"], i["line"]) for i in report["issues"]],
                         [("unresolved_marker", 1), ("uncited_float", 2)])

    def test_supplement_self_citations_and_appendix_do_not_replace_main_citations(self) -> None:
        main = self.source("main.tex", r"\appendix" + "\n" + r"See \ref{tab:catalog}.")
        supp = self.source("extra.tex", r"""See \Cref{tab:catalog,fig:map,tab:local}.
\begin{longtable}{lr}
\caption{Catalog.}\label{tab:catalog}\\
\end{longtable}
\begin{figure*}\label{fig:map}\end{figure*}
\begin{table}\label{tab:local}\end{table}
""")
        audit = _load_module()
        report = audit.audit_document(main, supplement_paths=[supp])
        self.assertEqual(report["float_labels"], 3)
        self.assertEqual([(i["check"], i["line"]) for i in report["issues"]],
                         [("uncited_float", n) for n in (3, 5, 6)])
        main.write_text(r"See \Cref{tab:catalog,fig:map,tab:local}.", encoding="utf-8")
        self.assertTrue(audit.audit_document(main, supplement_paths=[supp])["ok"])

    def test_clean_working_and_submission_manuscript(self) -> None:
        audit = _load_module()
        supp = self.root / "supplement.tex"
        supp.write_text(
            "\\section{Extended Tables}\\label{supp:tables}\n"
            "\\begin{table}\\label{tab:s1}\\caption{Lookup.}\\end{table}\n",
            encoding="utf-8",
        )
        main = self.root / "main.tex"
        main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "% \\david{Define residual here.}\n"
            "% Addressed: Defined residual problem in sentence two.\n"
            "See \\Cref{fig:overview}, \\Cref{app:proofs}, \\Cref{supp:tables}, and \\Cref{tab:s1}.\n"
            "\\begin{figure}\\label{fig:overview}\\caption{Overview.}\\end{figure}\n"
            "\\appendix\n"
            "\\section{Proofs}\\label{app:proofs}\n"
            "Proof text.\n"
            "\\end{document}\n",
            encoding="utf-8",
        )

        working = audit.audit_document(main, mode="working", supplement_paths=[supp])
        self.assertTrue(working["ok"], working["issues"])
        self.assertEqual(working["author_comments"], 1)
        self.assertEqual(working["back_section_labels"], 2)
        self.assertEqual(working["float_labels"], 2)

        submission = audit.audit_document(main, mode="submission", supplement_paths=[supp])
        self.assertFalse(submission["ok"])
        checks = {item["check"] for item in submission["issues"]}
        self.assertIn("private_comment_in_submission", checks)

    def test_detects_uncited_back_matter_repo_paths_emdash_and_missing_disposition(self) -> None:
        audit = _load_module()
        child = self.root / "results.tex"
        child.write_text(
            "Raw outputs live in paper/data/run_1/ across 16 shards---details omitted.\n"
            "\\pending{Fill table.}\n"
            "% \\david{Explain why 50 s happened.}\n"
            "Next sentence without disposition.\n",
            encoding="utf-8",
        )
        main = self.root / "main.tex"
        main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "\\input{results}\n"
            "\\begin{table}\\label{tab:orphan}\\caption{Orphan.}\\end{table}\n"
            "\\appendix\n"
            "\\section{Orphan Proofs}\\label{app:orphan}\n"
            "Unreferenced section.\n"
            "\\end{document}\n",
            encoding="utf-8",
        )

        report = audit.audit_document(main, mode="working")
        self.assertFalse(report["ok"])
        checks = {item["check"] for item in report["issues"]}
        self.assertLessEqual({
            "repo_path",
            "shard_trivia",
            "em_dash",
            "unresolved_marker",
            "missing_comment_disposition",
            "uncited_float",
            "uncited_back_matter_section",
        }, checks)

    def test_submission_mode_rejects_active_review_macros_in_preamble_and_body(self) -> None:
        audit = _load_module()
        main = self.source(
            "main.tex",
            "\\documentclass{article}\n"
            "\\ifdefined\\SHOWCOMMENTS\n"
            "\\fi\n"
            "\\newcommand{\\coauthornote}[1]{#1}\n"
            "\\author{A. Author\\coauthornote{Check affiliation}}\n"
            "\\begin{document}\n"
            "\\reviewnote{David}{Q}{Addressed}{A}\n"
            "\\reviewnotepending{Alice}{Q}{Pending}{A}\n"
            "\\reviewbanner{Draft}\n"
            "\\coauthor{Alice}\n"
            "{Check \\emph{this}}\n"
            "\\end{document}\n",
        )
        supp = self.source(
            "supp.tex",
            "\\providecommand{\\coauthor}[2]{#1: #2}\n"
            "\\coauthornote{Supp check}\n",
        )
        working = audit.audit_document(main, mode="working", supplement_paths=[supp])
        self.assertTrue(working["ok"], working["issues"])

        submission = audit.audit_document(main, mode="submission", supplement_paths=[supp])
        self.assertFalse(submission["ok"])
        found = [(i["check"], i["file"], i["line"]) for i in submission["issues"]]
        self.assertEqual(
            found,
            [
                ("review_macro_in_submission", str(main), 2),
                ("review_macro_in_submission", str(main), 4),
                ("review_macro_in_submission", str(main), 5),
                ("review_macro_in_submission", str(main), 7),
                ("review_macro_in_submission", str(main), 8),
                ("review_macro_in_submission", str(main), 9),
                ("review_macro_in_submission", str(main), 10),
                ("review_macro_in_submission", str(supp), 1),
                ("review_macro_in_submission", str(supp), 2),
            ],
        )

        clean_main = self.source(
            "clean.tex",
            "\\documentclass{article}\n"
            "\\newcommand{\\coauthor}[1]{#1}\n"
            "\\begin{document}\n"
            "\\coauthor{Jane Doe}\n"
            "\\end{document}\n",
        )
        clean_report = audit.audit_document(clean_main, mode="submission")
        self.assertTrue(clean_report["ok"], clean_report["issues"])

    def test_submission_audit_rejects_build_review_pdf_staged_tree(self) -> None:
        builder = _load_review_builder()
        audit = _load_module()
        src = self.root / "src_staged_audit"
        src.mkdir()
        main = src / "main.tex"
        main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "% \\david{Check equation.}\n"
            "% Addressed: Checked.\n"
            "Body text.\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        stage_dir = self.root / "stage_audit"
        staged_main, _, _ = builder.stage_review_tree(main, stage_dir)
        report = audit.audit_document(staged_main, mode="submission")
        self.assertFalse(report["ok"])
        self.assertIn(
            "review_macro_in_submission",
            {i["check"] for i in report["issues"]},
        )


BUILD_REVIEW_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "skills"
    / "paper-writing"
    / "scripts"
    / "build_review_pdf.py"
)


def _load_review_builder():
    spec = importlib.util.spec_from_file_location(
        "paper_writing_build_review_pdf", BUILD_REVIEW_SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PaperWritingReviewBuilderTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_transforms_archived_comments_and_escapes_tex_specials(self) -> None:
        builder = _load_review_builder()
        source = (
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "\\maketitle\n"
            "% \\section{Old heading}\n"
            "% \\david{D01: Check 83\\% vs 50% and x_B -> Q_r ($10)?}\n"
            "% Addressed: Fixed x_B -> Q_r at 83\\% and $10.\n"
            "% \\alice{Verify table #2.}\n"
            "% Pending (Alice): Waiting on run #2.\n"
            "Body text.\n"
            "\\end{document}\n"
        )
        rendered, count = builder.transform_tex_source(source, is_root=True)
        self.assertEqual(count, 2)
        self.assertTrue(rendered.startswith("\\def\\SHOWCOMMENTS{}\n"))
        self.assertIn("\\providecommand{\\reviewnote}[4]", rendered)
        self.assertIn("% \\section{Old heading}", rendered)
        self.assertIn(
            "\\reviewnote{David}{D01: Check 83\\% vs 50\\% and x\\_B $\\to$ Q\\_r (\\$10)?}"
            "{Addressed}{Fixed x\\_B $\\to$ Q\\_r at 83\\% and \\$10.}",
            rendered,
        )
        self.assertIn(
            "\\reviewnotepending{Alice}{Verify table \\#2.}"
            "{Pending (Alice)}{Waiting on run \\#2.}",
            rendered,
        )
        self.assertIn("\\reviewbanner{", rendered)

    def test_stages_child_inputs_without_modifying_canonical_source(self) -> None:
        builder = _load_review_builder()
        sec_dir = self.root / "sections"
        sec_dir.mkdir()
        child = sec_dir / "intro.tex"
        child_original = (
            "% \\david{Tighten opening.}\n"
            "% Addressed: Tightened opening paragraph.\n"
            "Intro prose.\n"
        )
        child.write_text(child_original, encoding="utf-8")
        main = self.root / "main.tex"
        main_original = (
            "\\documentclass{article}\n"
            "\\newcommand{\\reviewnote}[4]{}\n"
            "\\begin{document}\n"
            "\\input{sections/intro}\n"
            "\\end{document}\n"
        )
        main.write_text(main_original, encoding="utf-8")

        stage_dir = self.root / "stage"
        staged_main, count, files_transformed = builder.stage_review_tree(main, stage_dir)
        self.assertEqual(count, 1)
        self.assertEqual(files_transformed, 2)
        self.assertNotIn("\\providecommand{\\reviewnote}", staged_main.read_text(encoding="utf-8"))
        self.assertIn(
            "\\reviewnote{David}{Tighten opening.}{Addressed}{Tightened opening paragraph.}",
            (stage_dir / "sections" / "intro.tex").read_text(encoding="utf-8"),
        )
        # Canonical sources stay untouched.
        self.assertEqual(main.read_text(encoding="utf-8"), main_original)
        self.assertEqual(child.read_text(encoding="utf-8"), child_original)

    def test_hoists_review_boxes_before_runin_paragraph_headings(self) -> None:
        builder = _load_review_builder()
        source = (
            "\\paragraph{Block lifting.}\n"
            "\\label{par:lift}\n"
            "% C01\n"
            "% \\david{First comment.}\n"
            "% Addressed: Handled first.\n"
            "% \\david{Second comment.}\n"
            "% Pending: Waiting on rerun.\n"
            "Body sentence starts here.\n"
            "% \\david{Trailing comment.}\n"
            "% Addressed: Handled trailing.\n"
        )
        rendered, count = builder.transform_tex_source(source, is_root=False)
        self.assertEqual(count, 3)
        first_pos = rendered.index("\\reviewnote{David}{First comment.}")
        second_pos = rendered.index("\\reviewnotepending{David}{Second comment.}")
        para_pos = rendered.index("\\paragraph{Block lifting.}")
        body_pos = rendered.index("Body sentence starts here.")
        trailing_pos = rendered.index("\\reviewnote{David}{Trailing comment.}")
        self.assertLess(first_pos, second_pos)
        self.assertLess(second_pos, para_pos)
        self.assertLess(para_pos, body_pos)
        self.assertLess(body_pos, trailing_pos)

    def test_stage_review_tree_excludes_stale_root_artifacts_and_regenerable_bbl(self) -> None:
        builder = _load_review_builder()
        src = self.root / "src"
        sec_dir = src / "sections"
        sec_dir.mkdir(parents=True)
        main = src / "main.tex"
        main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "\\include{sections/intro}\n"
            "\\input{sections/macros}\n"
            "\\bibliographystyle{unsrt}\n"
            "\\bibliography{refs}\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        (sec_dir / "intro.tex").write_text("Intro text.\n", encoding="utf-8")
        (sec_dir / "macros.tex").write_text("% macro file\n", encoding="utf-8")
        (src / "refs.bib").write_text(
            "@article{a, author={A. Author}, title={T}, journal={J}, year={2025}}\n",
            encoding="utf-8",
        )
        stale_files = [
            "main.aux",
            "main.bbl",
            "main.blg",
            "main.fdb_latexmk",
            "main.fls",
            "main.out",
            "main.pdf",
            "main-blx.bib",
            "mainNotes.bib",
            "sections/intro.aux",
        ]
        for rel in stale_files:
            (src / rel).write_text("stale\n", encoding="utf-8")
        (sec_dir / "macros.aux").write_text("unrelated input aux\n", encoding="utf-8")
        (src / "supplementary.aux").write_text("xr target\n", encoding="utf-8")
        (src / "fig1.pdf").write_bytes(b"%PDF-1.4\n")

        stage_dir = self.root / "stage"
        with mock.patch.dict(os.environ, {"BIBINPUTS": ""}):
            builder.stage_review_tree(main, stage_dir)

        for rel in stale_files:
            self.assertFalse((stage_dir / rel).exists(), f"{rel} should be excluded")
        self.assertTrue((stage_dir / "refs.bib").exists())
        self.assertTrue((stage_dir / "sections" / "macros.aux").exists())
        self.assertTrue((stage_dir / "supplementary.aux").exists())
        self.assertTrue((stage_dir / "fig1.pdf").exists())

    def test_stage_review_tree_preserves_prebuilt_bbl_when_no_bib_source_exists(self) -> None:
        builder = _load_review_builder()
        src = self.root / "src_nobib"
        src.mkdir()
        main = src / "main.tex"
        main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "Cite \\cite{a}.\n"
            "\\bibliographystyle{unsrt}\n"
            "\\bibliography{refs}\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        (src / "main.bbl").write_text("\\begin{thebibliography}{1}\n\\end{thebibliography}\n", encoding="utf-8")
        (src / "main.aux").write_text("\\relax\n", encoding="utf-8")

        stage_dir = self.root / "stage_nobib"
        with mock.patch.dict(os.environ, {"BIBINPUTS": ""}):
            builder.stage_review_tree(main, stage_dir)

        self.assertTrue((stage_dir / "main.bbl").exists())
        self.assertFalse((stage_dir / "main.aux").exists())

    def test_stage_review_tree_partial_bibliography_preserves_prebuilt_bbl(self) -> None:
        builder = _load_review_builder()
        for name, body in (
            ("bibtex", "\\bibliography{refs,missing}\n"),
            ("biblatex", "\\addbibresource{refs.bib}\n\\addbibresource{missing.bib}\n"),
        ):
            with self.subTest(case=name):
                src = self.root / f"src_partial_{name}"
                src.mkdir()
                main = src / "main.tex"
                main.write_text(
                    "\\documentclass{article}\n\\begin{document}\n" + body + "\\end{document}\n",
                    encoding="utf-8",
                )
                (src / "refs.bib").write_text("@article{a, title={T}}\n", encoding="utf-8")
                (src / "main.bbl").write_text("\\begin{thebibliography}{1}\n\\end{thebibliography}\n", encoding="utf-8")
                stage_dir = self.root / f"stage_partial_{name}"
                with mock.patch.dict(os.environ, {"BIBINPUTS": ""}):
                    builder.stage_review_tree(main, stage_dir)
                self.assertTrue((stage_dir / "main.bbl").exists())

    def test_stage_review_tree_handles_symlinked_multiline_and_addbibresource_bibs(self) -> None:
        builder = _load_review_builder()
        shared = self.root / "shared_bib"
        shared.mkdir()
        shared_refs = shared / "refs.bib"
        shared_refs.write_text("@article{a, title={T}}\n", encoding="utf-8")

        cases = (
            ("symlink_multiline", "\\bibliography{\n  refs\n}\n", False),
            ("addbibresource_ext", "\\addbibresource{refs.bib}\n", False),
            ("addbibresource_noext", "\\addbibresource{refs}\n", True),
        )
        for name, body, expect_bbl_kept in cases:
            with self.subTest(case=name):
                src = self.root / f"src_{name}"
                src.mkdir()
                main = src / "main.tex"
                main.write_text(
                    "\\documentclass{article}\n\\begin{document}\n" + body + "\\end{document}\n",
                    encoding="utf-8",
                )
                (src / "refs.bib").symlink_to(shared_refs)
                (src / "main.bbl").write_text("\\begin{thebibliography}{1}\n\\end{thebibliography}\n", encoding="utf-8")
                stage_dir = self.root / f"stage_{name}"
                with mock.patch.dict(os.environ, {"BIBINPUTS": ""}):
                    builder.stage_review_tree(main, stage_dir)
                self.assertEqual((stage_dir / "main.bbl").exists(), expect_bbl_kept)

    def test_stage_review_tree_resolves_bibinputs_against_stage_dir(self) -> None:
        builder = _load_review_builder()
        shared = self.root / "bibinputs_shared"
        nested = shared / "nested"
        nested.mkdir(parents=True)
        shared_refs = nested / "refs.bib"
        shared_refs.write_text("@article{a, title={T}}\n", encoding="utf-8")

        cwd_dir = self.root / "caller_cwd"
        cwd_dir.mkdir()
        (cwd_dir / "refs.bib").write_text("@article{a, title={Wrong CWD}}\n", encoding="utf-8")

        src = self.root / "src_bibinputs"
        src.mkdir()
        main = src / "main.tex"
        main.write_text(
            "\\documentclass{article}\n\\begin{document}\n\\bibliography{refs}\n\\end{document}\n",
            encoding="utf-8",
        )
        (src / "main.bbl").write_text("\\begin{thebibliography}{1}\n\\end{thebibliography}\n", encoding="utf-8")

        old_cwd = os.getcwd()
        try:
            os.chdir(cwd_dir)
            for label, bibinputs, expect_bbl_kept in (
                ("relative_parent", "../bibinputs_shared/nested", True),
                ("relative_dot_caller_cwd", ".", True),
                ("recursive_abs", f"{shared}//", False),
            ):
                with self.subTest(case=label):
                    stage_dir = self.root / f"stage_bibinputs_{label}"
                    with mock.patch.dict(os.environ, {"BIBINPUTS": bibinputs}):
                        builder.stage_review_tree(main, stage_dir)
                    self.assertEqual((stage_dir / "main.bbl").exists(), expect_bbl_kept)
        finally:
            os.chdir(old_cwd)

        abs_src = self.root / "src_abs_bib"
        abs_src.mkdir()
        abs_main = abs_src / "main.tex"
        abs_main.write_text(
            "\\documentclass{article}\n\\begin{document}\n"
            f"\\bibliography{{{nested / 'refs'}}}\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        (abs_src / "main.bbl").write_text("\\begin{thebibliography}{1}\n\\end{thebibliography}\n", encoding="utf-8")
        abs_stage = self.root / "stage_abs_bib"
        with mock.patch.dict(os.environ, {"BIBINPUTS": ""}):
            builder.stage_review_tree(abs_main, abs_stage)
        self.assertFalse((abs_stage / "main.bbl").exists())

    @unittest.skipIf(
        shutil.which("latexmk") is None or shutil.which("pdftotext") is None,
        "latexmk and pdftotext are required for end-to-end review PDF build test",
    )
    def test_build_review_pdf_ignores_stale_in_tree_bbl_and_aux(self) -> None:
        builder = _load_review_builder()
        src = self.root / "src_build"
        src.mkdir()
        (src / "refs.bib").write_text(
            "@article{alpha, author={A. Alpha}, title={Alpha Title}, journal={J}, year={2025}}\n"
            "@article{beta, author={B. Beta}, title={Beta Title}, journal={J}, year={2026}}\n",
            encoding="utf-8",
        )
        main = src / "main.tex"
        main.write_text(
            "\\documentclass{article}\n"
            "\\begin{document}\n"
            "First \\cite{beta}, second \\cite{alpha}.\n"
            "\\bibliographystyle{unsrt}\n"
            "\\bibliography{refs}\n"
            "\\end{document}\n",
            encoding="utf-8",
        )
        (src / "main.bbl").write_text(
            "\\begin{thebibliography}{1}\n"
            "\\bibitem{alpha}\nA. Alpha. STALE BBL ENTRY ALPHA. 2025.\n"
            "\\bibitem{beta}\nB. Beta. STALE BBL ENTRY BETA. 2026.\n"
            "\\end{thebibliography}\n",
            encoding="utf-8",
        )
        (src / "main.aux").write_text(
            "\\relax\n\\citation{alpha}\n\\citation{beta}\n"
            "\\bibcite{alpha}{1}\n\\bibcite{beta}{2}\n",
            encoding="utf-8",
        )

        out_pdf = self.root / "review.pdf"
        report = builder.build_review_pdf(main, out_pdf)
        self.assertTrue(report["ok"])
        self.assertEqual(report["warning_count"], 0)
        text = subprocess.check_output(["pdftotext", str(out_pdf), "-"], text=True)
        self.assertNotIn("STALE BBL ENTRY", text)
        self.assertIn("First [1], second [2]", text)
        self.assertLess(text.index("Beta title"), text.index("Alpha title"))
