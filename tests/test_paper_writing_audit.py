"""Tests for skills/paper-writing/scripts/audit_latex.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path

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


def test_clean_working_and_submission_manuscript(tmp_path: Path) -> None:
    audit = _load_module()
    supp = tmp_path / "supplement.tex"
    supp.write_text(
        "\\section{Extended Tables}\\label{supp:tables}\n"
        "\\begin{table}\\label{tab:s1}\\caption{Lookup.}\\end{table}\n",
        encoding="utf-8",
    )
    main = tmp_path / "main.tex"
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
    assert working["ok"] is True
    assert working["author_comments"] == 1
    assert working["back_section_labels"] == 2
    assert working["float_labels"] == 2

    submission = audit.audit_document(main, mode="submission", supplement_paths=[supp])
    assert submission["ok"] is False
    checks = {item["check"] for item in submission["issues"]}
    assert "private_comment_in_submission" in checks


def test_detects_uncited_back_matter_repo_paths_emdash_and_missing_disposition(
    tmp_path: Path,
) -> None:
    audit = _load_module()
    child = tmp_path / "results.tex"
    child.write_text(
        "Raw outputs live in paper/data/run_1/ across 16 shards---details omitted.\n"
        "\\pending{Fill table.}\n"
        "% \\david{Explain why 50 s happened.}\n"
        "Next sentence without disposition.\n",
        encoding="utf-8",
    )
    main = tmp_path / "main.tex"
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
    assert report["ok"] is False
    checks = {item["check"] for item in report["issues"]}
    assert {
        "repo_path",
        "shard_trivia",
        "em_dash",
        "unresolved_marker",
        "missing_comment_disposition",
        "uncited_float",
        "uncited_back_matter_section",
    } <= checks
