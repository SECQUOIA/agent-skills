#!/usr/bin/env python3
"""Build a marked-up review PDF from a single canonical LaTeX manuscript.

Renders active author macros (when the document provides a ``\\SHOWCOMMENTS``
preamble toggle) together with archived previous-round comments formatted as
``% \\<author>{...}`` immediately followed by ``% Addressed: ...``,
``% Pending ...: ...``, ``% Decision needed ...: ...``, or ``% Declined: ...``
lines, without duplicating or modifying the canonical ``.tex`` source.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

INPUT_RE = re.compile(r"\\(?:input|include)\{([^}]+)\}")
INCLUDE_RE = re.compile(r"\\include\{([^}]+)\}")
BIB_CMD_RE = re.compile(r"\\(?:no)?bibliography\s*\{([^}]+)\}")
ADDBIB_CMD_RE = re.compile(r"\\addbibresource(?:\s*\[[^\]]*\])?\s*\{([^}]+)\}")
ROOT_BUILD_ARTIFACT_SUFFIXES = (
    ".aux",
    ".blg",
    ".bcf",
    ".run.xml",
    ".fls",
    ".fdb_latexmk",
    ".log",
    ".out",
    ".toc",
    ".lof",
    ".lot",
    ".idx",
    ".ilg",
    ".ind",
    ".nav",
    ".snm",
    ".vrb",
    ".brf",
    ".synctex.gz",
    ".pdf",
)
AUTHOR_COMMENT_RE = re.compile(r"^\s*%\s*\\([a-zA-Z]{2,20})\{(.*)\}\s*$")
DISPOSITION_RE = re.compile(
    r"^\s*%\s*(Addressed|Pending(?:\s*\([^)]*\))?|Decision needed(?:\s*\([^)]*\))?|Declined)\s*:\s*(.*)\s*$"
)
RUNIN_HEADING_RE = re.compile(
    r"^\s*\\(?:sub)?paragraph\*?\s*(?:\[[^\]]*\])?\{.*\}\s*(?:\\label\{[^}]*\}\s*)*(?:%.*)?$"
)
LABEL_ONLY_RE = re.compile(r"^\s*\\label\{[^}]*\}\s*(?:%.*)?$")
WARNING_RE = re.compile(
    r"LaTeX Warning:|Package .* Warning:|Overfull \\hbox|Underfull \\hbox|"
    r"Undefined control sequence|Missing character"
)

# Keep aligned with scripts/audit_latex.py so commented LaTeX commands are never
# mistaken for coauthor comments.
NON_AUTHOR_MACROS = {
    "section",
    "subsection",
    "subsubsection",
    "paragraph",
    "begin",
    "end",
    "input",
    "include",
    "label",
    "ref",
    "cref",
    "Cref",
    "cite",
    "caption",
    "centering",
    "includegraphics",
    "newcommand",
    "renewcommand",
    "providecommand",
    "usepackage",
    "emph",
    "textbf",
    "texttt",
    "todo",
    "pending",
    "item",
    "footnote",
    "ifdefined",
    "ifshowcomments",
    "else",
    "fi",
    "def",
}

FALLBACK_MACROS = r"""
% Auto-injected review-PDF macros (added only when canonical source lacks them)
\makeatletter
\@ifpackageloaded{xcolor}{}{\usepackage{xcolor}}
\makeatother
\definecolor{revCommentBorder}{HTML}{005A8D}
\definecolor{revCommentFill}{HTML}{F0F7FB}
\definecolor{revCoauthorBorder}{HTML}{6B3FA0}
\definecolor{revCoauthorFill}{HTML}{F7F2FC}
\definecolor{revDispAddressed}{HTML}{006E51}
\definecolor{revDispPending}{HTML}{B35C00}
\definecolor{revBannerFill}{HTML}{FFF8E6}
\definecolor{revBannerBorder}{HTML}{C68A00}
\providecommand{\coauthor}[2]{%
  \par\vspace{3pt}\noindent\fcolorbox{revCoauthorBorder}{revCoauthorFill}{%
    \parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{\raggedright\footnotesize
      \textbf{\textcolor{revCoauthorBorder}{#1:}} #2}}\par\vspace{3pt}}
\providecommand{\reviewnote}[4]{%
  \par\vspace{2.5pt}\noindent\fcolorbox{revCommentBorder}{revCommentFill}{%
    \parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{\raggedright\footnotesize
      \textbf{\textcolor{revCommentBorder}{#1:}} #2\\[2pt]
      \textbf{\textcolor{revDispAddressed}{#3:}} #4}}\par\vspace{2.5pt}}
\providecommand{\reviewnotepending}[4]{%
  \par\vspace{2.5pt}\noindent\fcolorbox{revDispPending}{revBannerFill}{%
    \parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{\raggedright\footnotesize
      \textbf{\textcolor{revDispPending}{#1:}} #2\\[2pt]
      \textbf{\textcolor{revDispPending}{#3:}} #4}}\par\vspace{2.5pt}}
\providecommand{\reviewbanner}[1]{%
  \par\vspace{-4pt}\noindent\fcolorbox{revBannerBorder}{revBannerFill}{%
    \parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{\raggedright\footnotesize
      \textbf{\textcolor{revBannerBorder!85!black}{Marked-up review draft:}} #1}}\par\vspace{6pt}}
""".lstrip("\n")


def tex_escape(text: str) -> str:
    """Escape plain review-comment text for safe LaTeX typesetting."""
    placeholder = "\x00ESCAPEDPCT\x00"
    escaped = text.replace(r"\%", placeholder)
    escaped = escaped.replace("\\", r"\textbackslash{}")
    escaped = escaped.replace("{", r"\{")
    escaped = escaped.replace("}", r"\}")
    escaped = escaped.replace("%", r"\%")
    escaped = escaped.replace("&", r"\&")
    escaped = escaped.replace("#", r"\#")
    escaped = escaped.replace("_", r"\_")
    escaped = escaped.replace("$", r"\$")
    escaped = escaped.replace("^", r"\textasciicircum{}")
    escaped = escaped.replace("~", r"\textasciitilde{}")
    escaped = escaped.replace("->", r"$\to$")
    escaped = escaped.replace(placeholder, r"\%")
    return escaped


def transform_tex_source(
    source_text: str,
    *,
    is_root: bool = True,
    inject_banner: bool = True,
) -> tuple[str, int]:
    """Convert archived ``% \\<author>{...}`` pairs into visible review macros."""
    lines = source_text.splitlines()
    out_lines: list[str] = []
    if is_root:
        out_lines.append(r"\def\SHOWCOMMENTS{}")

    has_reviewnote = r"\reviewnote" in source_text
    has_banner_call = r"\reviewbanner{" in source_text
    archived_count = 0
    pending_runin_idx: int | None = None
    idx = 0
    while idx < len(lines):
        raw_line = lines[idx]
        if is_root and not has_reviewnote and r"\begin{document}" in raw_line:
            out_lines.append(FALLBACK_MACROS.rstrip("\n"))
            has_reviewnote = True

        match = AUTHOR_COMMENT_RE.match(raw_line)
        if match and match.group(1) not in NON_AUTHOR_MACROS:
            author_raw = match.group(1)
            author = author_raw[0].upper() + author_raw[1:]
            comment_text = match.group(2).strip()

            disp_label: str | None = None
            disp_text = ""
            if idx + 1 < len(lines):
                disp_match = DISPOSITION_RE.match(lines[idx + 1])
                if disp_match:
                    disp_label = disp_match.group(1).strip()
                    disp_text = disp_match.group(2).strip()
                    idx += 1

            if disp_label is not None:
                macro = r"\reviewnote" if disp_label == "Addressed" else r"\reviewnotepending"
                rendered_box = (
                    f"{macro}{{{tex_escape(author)}}}{{{tex_escape(comment_text)}}}"
                    f"{{{tex_escape(disp_label)}}}{{{tex_escape(disp_text)}}}"
                )
            else:
                rendered_box = (
                    f"\\coauthor{{{tex_escape(author)}}}{{{tex_escape(comment_text)}}}"
                )

            if pending_runin_idx is not None:
                out_lines.insert(pending_runin_idx, rendered_box)
                pending_runin_idx += 1
            else:
                out_lines.append(rendered_box)
            archived_count += 1
        else:
            out_lines.append(raw_line)
            stripped = raw_line.strip()
            if RUNIN_HEADING_RE.match(raw_line):
                pending_runin_idx = len(out_lines) - 1
            elif stripped and not stripped.startswith("%") and not LABEL_ONLY_RE.match(raw_line):
                pending_runin_idx = None
            if (
                is_root
                and inject_banner
                and not has_banner_call
                and stripped == r"\maketitle"
            ):
                out_lines.append(
                    r"\reviewbanner{Displays active author macros and archived "
                    r"previous-round comments with dispositions inline.}"
                )
                has_banner_call = True
        idx += 1

    return "\n".join(out_lines) + "\n", archived_count


def _strip_comment(line: str) -> str:
    escaped = False
    for i, ch in enumerate(line):
        if ch == "\\" and not escaped:
            escaped = True
            continue
        if ch == "%" and not escaped:
            return line[:i]
        escaped = False
    return line


def _resolve_child_tex(base_dir: Path, raw_target: str) -> Path | None:
    target = raw_target.strip()
    if not target or "\\" in target:
        return None
    base_resolved = base_dir.resolve()
    for candidate in (base_resolved / target, base_resolved / f"{target}.tex"):
        norm_candidate = Path(os.path.abspath(candidate))
        if (
            candidate.is_file()
            and candidate.suffix == ".tex"
            and norm_candidate.is_relative_to(base_resolved)
        ):
            return norm_candidate
    return None


def _collect_local_tex_files(main_tex: Path) -> set[Path]:
    root_dir = main_tex.parent.resolve()
    found: set[Path] = set()
    stack = [root_dir / main_tex.name]
    while stack:
        current = stack.pop()
        if current in found:
            continue
        found.add(current)
        text = current.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            code = _strip_comment(line)
            for match in INPUT_RE.finditer(code):
                child = _resolve_child_tex(root_dir, match.group(1))
                if child is not None and child not in found:
                    stack.append(child)
    return found


def _collect_included_aux_rel_paths(local_tex: set[Path], src_root: Path) -> set[Path]:
    included_aux: set[Path] = set()
    for tex_path in local_tex:
        text = tex_path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            code = _strip_comment(line)
            for match in INCLUDE_RE.finditer(code):
                child = _resolve_child_tex(src_root, match.group(1))
                if child is not None:
                    included_aux.add(child.relative_to(src_root).with_suffix(".aux"))
    return included_aux


def _bib_source_is_reachable(
    raw_target: str, src_root: Path, *, allow_implicit_ext: bool = True
) -> bool:
    target = raw_target.strip()
    if not target or "\\" in target:
        return False
    candidates = (
        (target,)
        if (not allow_implicit_ext or target.endswith(".bib"))
        else (target, f"{target}.bib")
    )
    for name in candidates:
        target_path = Path(name)
        if target_path.is_absolute():
            if target_path.is_file():
                return True
            continue
        in_tree = src_root / name
        if Path(os.path.abspath(in_tree)).is_relative_to(src_root) and in_tree.is_file():
            return True
        if ".." in target_path.parts:
            continue
        for raw_dir in os.environ.get("BIBINPUTS", "").split(os.pathsep):
            if not raw_dir:
                continue
            recursive = raw_dir.endswith("//")
            cleaned = raw_dir.rstrip("/") or "/"
            bib_dir_raw = Path(cleaned)
            if bib_dir_raw.is_absolute():
                bib_dir = bib_dir_raw
            else:
                cand_dir = Path(os.path.abspath(src_root / bib_dir_raw))
                if not cand_dir.is_relative_to(src_root):
                    continue
                bib_dir = cand_dir
            if (bib_dir / target_path).is_file():
                return True
            if recursive and bib_dir != Path("/") and bib_dir.is_dir():
                for dirpath, _, _ in os.walk(bib_dir):
                    if (Path(dirpath) / target_path).is_file():
                        return True
    return False


def _has_regenerable_bibliography(local_tex: set[Path], src_root: Path) -> bool:
    targets: list[tuple[str, bool]] = []
    for tex_path in local_tex:
        text = tex_path.read_text(encoding="utf-8", errors="replace")
        stripped = "\n".join(_strip_comment(line) for line in text.splitlines())
        for match in BIB_CMD_RE.finditer(stripped):
            for item in match.group(1).split(","):
                cleaned = item.strip()
                if cleaned:
                    targets.append((cleaned, True))
        for match in ADDBIB_CMD_RE.finditer(stripped):
            cleaned = match.group(1).strip()
            if cleaned:
                targets.append((cleaned, False))
    return bool(targets) and all(
        _bib_source_is_reachable(name, src_root, allow_implicit_ext=allow_ext)
        for name, allow_ext in targets
    )


def stage_review_tree(main_tex: Path, stage_dir: Path) -> tuple[Path, int, int]:
    """Stage a temporary build tree mirroring ``main_tex.parent`` with transformed TeX."""
    src_root = main_tex.parent.resolve()
    main_staged_src = src_root / main_tex.name
    local_tex = _collect_local_tex_files(main_staged_src)

    stage_dir.mkdir(parents=True, exist_ok=True)
    # Symlink non-transformed sibling entries first, then materialize transformed subtrees.
    tex_rel_paths = {p.relative_to(src_root) for p in local_tex}
    skip_rel_paths: set[Path] = {
        Path(f"{main_staged_src.stem}{suffix}") for suffix in ROOT_BUILD_ARTIFACT_SUFFIXES
    }
    skip_rel_paths.add(Path(f"{main_staged_src.stem}-blx.bib"))
    skip_rel_paths.add(Path(f"{main_staged_src.stem}Notes.bib"))
    if _has_regenerable_bibliography(local_tex, src_root):
        skip_rel_paths.add(Path(f"{main_staged_src.stem}.bbl"))
    skip_rel_paths.update(_collect_included_aux_rel_paths(local_tex, src_root))
    dirs_with_tex: set[Path] = {Path(".")}
    for rel in tex_rel_paths:
        for parent in rel.parents:
            dirs_with_tex.add(parent)

    def _mirror_dir(rel_dir: Path) -> None:
        src_dir = src_root / rel_dir
        dst_dir = stage_dir / rel_dir
        dst_dir.mkdir(parents=True, exist_ok=True)
        for entry in sorted(src_dir.iterdir()):
            rel_entry = entry.relative_to(src_root)
            dst_entry = stage_dir / rel_entry
            if entry.is_dir():
                if rel_entry in dirs_with_tex:
                    _mirror_dir(rel_entry)
                else:
                    os.symlink(entry, dst_entry)
            elif rel_entry not in tex_rel_paths and rel_entry not in skip_rel_paths:
                os.symlink(entry, dst_entry)

    _mirror_dir(Path("."))

    total_comments = 0
    for tex_path in sorted(local_tex):
        rel = tex_path.relative_to(src_root)
        dst = stage_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        transformed, count = transform_tex_source(
            tex_path.read_text(encoding="utf-8"),
            is_root=(tex_path == main_staged_src),
        )
        dst.write_text(transformed, encoding="utf-8")
        total_comments += count

    staged_main = stage_dir / main_staged_src.relative_to(src_root)
    return staged_main, total_comments, len(local_tex)


def build_review_pdf(main_tex: Path, output_pdf: Path) -> dict:
    """Compile a marked-up review PDF from ``main_tex`` into ``output_pdf``."""
    latexmk = shutil.which("latexmk")
    if latexmk is None:
        raise RuntimeError("latexmk not found on PATH; cannot compile review PDF.")

    with tempfile.TemporaryDirectory(prefix="review_pdf_") as tmp:
        tmp_path = Path(tmp)
        stage_dir = tmp_path / "stage"
        build_dir = tmp_path / "build"
        build_dir.mkdir(parents=True, exist_ok=True)

        staged_main, comments_count, files_transformed = stage_review_tree(main_tex, stage_dir)
        cmd = [
            latexmk,
            "-pdf",
            "-interaction=nonstopmode",
            "-halt-on-error",
            f"-outdir={build_dir}",
            staged_main.name,
        ]
        proc = subprocess.run(
            cmd,
            cwd=staged_main.parent,
            capture_output=True,
            text=True,
            check=False,
        )
        built_pdf = build_dir / f"{staged_main.stem}.pdf"
        log_path = build_dir / f"{staged_main.stem}.log"
        if proc.returncode != 0 or not built_pdf.is_file():
            tail = (proc.stdout + "\n" + proc.stderr).strip()[-1500:]
            raise RuntimeError(f"latexmk failed (rc={proc.returncode}):\n{tail}")

        output_pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(built_pdf, output_pdf)

        warnings: list[str] = []
        if log_path.is_file():
            for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if WARNING_RE.search(line):
                    warnings.append(line.strip())

        return {
            "ok": True,
            "source": str(main_tex.resolve()),
            "output_pdf": str(output_pdf.resolve()),
            "files_transformed": files_transformed,
            "archived_comments": comments_count,
            "warning_count": len(warnings),
            "warnings": warnings[:25],
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("main_tex", type=Path, help="Canonical LaTeX source file.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output review PDF path (default: <stem>_review.pdf beside main_tex).",
    )
    parser.add_argument(
        "--stage-only",
        type=Path,
        default=None,
        help="Write the transformed root .tex file to this path without compiling.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    args = parser.parse_args(argv)

    if not args.main_tex.is_file():
        print(f"error: main TeX file not found: {args.main_tex}", file=sys.stderr)
        return 2

    if args.stage_only is not None:
        transformed, count = transform_tex_source(
            args.main_tex.read_text(encoding="utf-8"),
            is_root=True,
        )
        args.stage_only.parent.mkdir(parents=True, exist_ok=True)
        args.stage_only.write_text(transformed, encoding="utf-8")
        report = {
            "ok": True,
            "source": str(args.main_tex.resolve()),
            "staged_tex": str(args.stage_only.resolve()),
            "archived_comments": count,
        }
    else:
        out_pdf = args.output or args.main_tex.with_name(f"{args.main_tex.stem}_review.pdf")
        try:
            report = build_review_pdf(args.main_tex, out_pdf)
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        if "output_pdf" in report:
            print(
                f"[OK] review_pdf={report['output_pdf']} "
                f"archived_comments={report['archived_comments']} "
                f"warnings={report['warning_count']}"
            )
            for warn in report["warnings"]:
                print(f"  warning: {warn}")
        else:
            print(
                f"[OK] staged_tex={report['staged_tex']} "
                f"archived_comments={report['archived_comments']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
