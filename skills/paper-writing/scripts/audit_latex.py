#!/usr/bin/env python3
"""Read-only deterministic LaTeX manuscript auditor for the paper-writing skill.

Checks:
- Every figure and table label is cited from the manuscript.
- Every section/subsection label in the appendix or supplement is cited from the main body.
- No repository paths, shard-count trivia, unresolved \\todo/\\pending markers, or prose em-dashes.
- Working mode: every archived author comment (`% \\<author>{...}`) has an immediate disposition
  line (`% Addressed:`, `% Pending`, `% Decision needed`, or `% Declined:`).
- Submission mode: zero archived author comments or disposition lines remain in the LaTeX source.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

INPUT_RE = re.compile(r"\\(?:input|include)\{([^}]+)\}")
LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
REF_RE = re.compile(r"\\(?:[Cc]ref|ref|eqref|autoref|pageref|hyperref\[)\{?([^}\]]+)\}?")
SEC_START_RE = re.compile(r"\\(?:section|subsection|subsubsection)\*?\{")
ENV_BEGIN_RE = re.compile(r"\\begin\{(figure|table)\*?\}")
ENV_END_RE = re.compile(r"\\end\{(figure|table)\*?\}")
APPENDIX_RE = re.compile(r"\\appendix\b")
AUTHOR_COMMENT_RE = re.compile(r"^\s*%\s*\\([a-zA-Z]{2,20})\{")
DISPOSITION_RE = re.compile(
    r"^\s*%\s*(Addressed|Pending(?:\s*\([^)]*\))?|Decision needed(?:\s*\([^)]*\))?|Declined)\s*:"
)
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
    "usepackage",
    "emph",
    "textbf",
    "texttt",
    "todo",
    "pending",
    "item",
    "footnote",
}
REPO_PATH_RE = re.compile(
    r"(?:paper/data/|results/audit_archives/|scripts/[A-Za-z0-9_.-]+\.(?:py|jl|sh)|\.tar\.gz\b)"
)
SHARD_RE = re.compile(r"\b\d+\s+(?:fresh\s+|independent\s+|verified\s+|concurrent\s+)*shards?\b", re.I)
PENDING_RE = re.compile(r"\\(?:todo|pending)\{")
PROSE_EMDASH_RE = re.compile(r"[A-Za-z0-9\)](?:\s*---\s*|---)[A-Za-z0-9\(]")


def strip_comment(line: str) -> str:
    """Return the non-comment prefix of a LaTeX source line."""
    escaped = False
    for idx, ch in enumerate(line):
        if ch == "\\" and not escaped:
            escaped = True
            continue
        if ch == "%" and not escaped:
            return line[:idx]
        escaped = False
    return line


def resolve_input_path(base_dir: Path, raw_target: str) -> Path | None:
    target = raw_target.strip()
    if "\\" in target:
        return None
    cand = base_dir / target
    if cand.is_file():
        return cand
    if not target.endswith(".tex"):
        cand_tex = base_dir / f"{target}.tex"
        if cand_tex.is_file():
            return cand_tex
    return None


def expand_tex(root_path: Path, seen: set[Path] | None = None) -> list[tuple[Path, int, str]]:
    """Expand a LaTeX document and its local \\input/\\include files in reading order."""
    if seen is None:
        seen = set()
    resolved = root_path.resolve()
    if resolved in seen:
        return []
    seen.add(resolved)
    base_dir = resolved.parent
    out: list[tuple[Path, int, str]] = []
    for lineno, raw_line in enumerate(resolved.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        out.append((resolved, lineno, raw_line))
        code = strip_comment(raw_line)
        for match in INPUT_RE.finditer(code):
            child = resolve_input_path(base_dir, match.group(1))
            if child is not None:
                out.extend(expand_tex(child, seen))
    return out


def extract_refs(text: str) -> set[str]:
    refs: set[str] = set()
    for match in REF_RE.finditer(text):
        for item in match.group(1).split(","):
            key = item.strip()
            if key:
                refs.add(key)
    return refs


def audit_document(
    main_path: Path,
    *,
    mode: str = "working",
    supplement_paths: list[Path] | None = None,
) -> dict:
    lines = expand_tex(main_path)
    issues: list[dict] = []

    main_code_parts: list[str] = []
    back_code_parts: list[str] = []
    in_back_matter = False
    in_float: str | None = None
    float_labels: list[tuple[str, str, str, int]] = []
    back_section_labels: list[tuple[str, str, int]] = []
    pending_section = False

    for path, lineno, raw_line in lines:
        code = strip_comment(raw_line)
        if APPENDIX_RE.search(code):
            in_back_matter = True

        if in_back_matter:
            back_code_parts.append(code)
        else:
            main_code_parts.append(code)

        if ENV_BEGIN_RE.search(code):
            in_float = ENV_BEGIN_RE.search(code).group(1)
        if SEC_START_RE.search(code):
            pending_section = True

        for lbl_match in LABEL_RE.finditer(code):
            lbl = lbl_match.group(1).strip()
            if in_float is not None:
                float_labels.append((lbl, in_float, str(path), lineno))
            elif in_back_matter and pending_section:
                back_section_labels.append((lbl, str(path), lineno))
                pending_section = False
            elif pending_section:
                pending_section = False

        if ENV_END_RE.search(code):
            in_float = None

        # Prose / hygiene checks on non-comment code
        if REPO_PATH_RE.search(code):
            issues.append({
                "check": "repo_path",
                "file": str(path),
                "line": lineno,
                "detail": REPO_PATH_RE.search(code).group(0),
            })
        if SHARD_RE.search(code):
            issues.append({
                "check": "shard_trivia",
                "file": str(path),
                "line": lineno,
                "detail": SHARD_RE.search(code).group(0),
            })
        if PENDING_RE.search(code):
            issues.append({
                "check": "unresolved_marker",
                "file": str(path),
                "line": lineno,
                "detail": code.strip()[:120],
            })
        if PROSE_EMDASH_RE.search(code):
            issues.append({
                "check": "em_dash",
                "file": str(path),
                "line": lineno,
                "detail": code.strip()[:120],
            })

    # Optional separate supplement files
    supp_lines_all: list[tuple[Path, int, str]] = []
    for sp in supplement_paths or []:
        slines = expand_tex(sp)
        supp_lines_all.extend(slines)
        pending_section = False
        in_float = None
        for path, lineno, raw_line in slines:
            code = strip_comment(raw_line)
            back_code_parts.append(code)
            if ENV_BEGIN_RE.search(code):
                in_float = ENV_BEGIN_RE.search(code).group(1)
            if SEC_START_RE.search(code):
                pending_section = True
            for lbl_match in LABEL_RE.finditer(code):
                lbl = lbl_match.group(1).strip()
                if in_float is not None:
                    float_labels.append((lbl, in_float, str(path), lineno))
                elif pending_section:
                    back_section_labels.append((lbl, str(path), lineno))
                    pending_section = False
            if ENV_END_RE.search(code):
                in_float = None
            if PENDING_RE.search(code):
                issues.append({
                    "check": "unresolved_marker",
                    "file": str(path),
                    "line": lineno,
                    "detail": code.strip()[:120],
                })
            if PROSE_EMDASH_RE.search(code):
                issues.append({
                    "check": "em_dash",
                    "file": str(path),
                    "line": lineno,
                    "detail": code.strip()[:120],
                })

    main_refs = extract_refs("\n".join(main_code_parts))
    all_refs = main_refs | extract_refs("\n".join(back_code_parts))

    for lbl, kind, fpath, lineno in float_labels:
        if lbl not in all_refs:
            issues.append({
                "check": "uncited_float",
                "file": fpath,
                "line": lineno,
                "detail": f"{kind} label '{lbl}' is never cited",
            })

    for lbl, fpath, lineno in back_section_labels:
        if lbl not in main_refs:
            issues.append({
                "check": "uncited_back_matter_section",
                "file": fpath,
                "line": lineno,
                "detail": f"appendix/supplement section label '{lbl}' is not cited from main body",
            })

    # Comment archival / stripping checks across all expanded files
    all_lines = lines + supp_lines_all
    author_comments_found = 0
    idx = 0
    while idx < len(all_lines):
        path, lineno, raw_line = all_lines[idx]
        m = AUTHOR_COMMENT_RE.match(raw_line)
        if m and m.group(1) not in NON_AUTHOR_MACROS:
            author_comments_found += 1
            if mode == "submission":
                issues.append({
                    "check": "private_comment_in_submission",
                    "file": str(path),
                    "line": lineno,
                    "detail": raw_line.strip()[:120],
                })
            else:
                # Look ahead through contiguous comment lines in the same file for a disposition line.
                found_disp = False
                j = idx + 1
                while j < len(all_lines) and all_lines[j][0] == path:
                    nxt = all_lines[j][2]
                    if not nxt.lstrip().startswith("%"):
                        break
                    if DISPOSITION_RE.match(nxt):
                        found_disp = True
                        break
                    if AUTHOR_COMMENT_RE.match(nxt) and AUTHOR_COMMENT_RE.match(nxt).group(1) not in NON_AUTHOR_MACROS:
                        break
                    j += 1
                if not found_disp:
                    issues.append({
                        "check": "missing_comment_disposition",
                        "file": str(path),
                        "line": lineno,
                        "detail": raw_line.strip()[:120],
                    })
        elif mode == "submission" and DISPOSITION_RE.match(raw_line):
            issues.append({
                "check": "private_comment_in_submission",
                "file": str(path),
                "line": lineno,
                "detail": raw_line.strip()[:120],
            })
        idx += 1

    return {
        "ok": len(issues) == 0,
        "mode": mode,
        "main": str(main_path.resolve()),
        "files_scanned": len({p for p, _, _ in all_lines}),
        "float_labels": len(float_labels),
        "back_section_labels": len(back_section_labels),
        "author_comments": author_comments_found,
        "issue_count": len(issues),
        "issues": issues,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("main_tex", type=Path, help="Path to the main LaTeX source file.")
    parser.add_argument(
        "--supplement",
        type=Path,
        action="append",
        default=[],
        help="Optional separate supplementary LaTeX source file (repeatable).",
    )
    parser.add_argument(
        "--mode",
        choices=("working", "submission"),
        default="working",
        help="Working drafts verify author-comment dispositions; submission mode rejects private comments.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)

    if not args.main_tex.is_file():
        print(f"error: main TeX file not found: {args.main_tex}", file=sys.stderr)
        return 2
    for sp in args.supplement:
        if not sp.is_file():
            print(f"error: supplement TeX file not found: {sp}", file=sys.stderr)
            return 2

    report = audit_document(args.main_tex, mode=args.mode, supplement_paths=args.supplement)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["ok"] else "FAIL"
        print(
            f"[{status}] mode={report['mode']} files={report['files_scanned']} "
            f"floats={report['float_labels']} back_sections={report['back_section_labels']} "
            f"author_comments={report['author_comments']} issues={report['issue_count']}"
        )
        for item in report["issues"]:
            print(f"  - {item['check']} ({item['file']}:{item['line']}): {item['detail']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
