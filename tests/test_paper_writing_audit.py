"""Tests for skills/paper-writing/scripts/audit_latex.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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
