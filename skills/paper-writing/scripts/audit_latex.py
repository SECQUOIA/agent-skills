#!/usr/bin/env python3
"""Read-only deterministic LaTeX manuscript auditor for the paper-writing skill.

Checks:
- Every figure and table label is cited from the manuscript.
- Every section/subsection label in the appendix or supplement is cited from the main body.
- No repository paths, shard-count trivia, unresolved \\todo/\\pending markers, or prose em-dashes.
- Working mode: every archived author comment (`% \\<author>{...}`) has an immediate disposition
  line (`% Addressed:`, `% Pending`, `% Decision needed`, or `% Declined:`).
- Submission mode: reject unresolved inputs, archived author comments and disposition lines.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Read definitions and inputs in source order, including multiple commands per line.
# A definition with arguments or a nonliteral body invalidates an earlier path value.
SOURCE_RE = re.compile(
    r"\\(?P<definition>newcommand|renewcommand|providecommand)\*?\s*"
    r"\{?\s*(?P<name>\\[A-Za-z@]+)\s*\}?\s*(?:\[0\]\s*)?(?:\{(?P<value>[^{}]*)\})?"
    r"|\\(?:input|include)\b\s*(?:\{(?P<target>(?:[^{}]|\{[^{}]*\})*)\}|(?P<bare>[^\s{}%]+))?"
)
PATH_MACRO_RE = re.compile(r"\\[A-Za-z@]+(?:\{\})?")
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


def resolve_input_path(
    base_dir: Path, raw_target: str, *, child_dir: Path | None = None,
    macros: dict[str, str] | None = None,
) -> Path | None:
    target = raw_target.strip()
    # Only expand simple zero-argument names. Bound cycles and growing definitions.
    for _ in range(64):
        match = PATH_MACRO_RE.search(target)
        if not match:
            break
        name = match.group().removesuffix("{}")
        if not macros or name not in macros or len(target) > 4096:
            return None
        target = target[:match.start()] + macros[name] + target[match.end():]
    if not target or "\\" in target or "\x00" in target or len(target) > 4096:
        return None
    suffixes = ("",) if target.endswith(".tex") else ("", ".tex")
    for directory in (base_dir, child_dir):
        if directory is None:
            continue
        for suffix in suffixes:
            candidate = directory / (target + suffix)
            try:
                if candidate.is_file():
                    return candidate.resolve()
            except (OSError, RuntimeError):
                return None
    return None


def expand_tex(
    root_path: Path, seen: set[Path] | None = None, *,
    unresolved_inputs: list[dict] | None = None,
) -> list[tuple[Path, int, str]]:
    """Expand one document with its own build root and path definitions."""
    if seen is None:
        seen = set()
    root_path = root_path.resolve()
    macros: dict[str, str] = {}
    active: set[Path] = set()
    out: list[tuple[Path, int, str]] = []

    def visit(path: Path) -> None:
        # A shared child may be read again after a directory macro changes.
        active.add(path)
        seen.add(path)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        code = "\n".join(map(strip_comment, lines))
        offset = emitted = 0
        lineno = 1
        for match in SOURCE_RE.finditer(code):
            if match["definition"]:
                name = match["name"]
                if match["definition"] != "providecommand" or name not in macros:
                    if match["value"] is None:
                        macros.pop(name, None)
                    else:
                        macros[name] = match["value"]
                continue
            lineno += code.count("\n", offset, match.start())
            offset = match.start()
            out.extend((path, i + 1, lines[i]) for i in range(emitted, lineno))
            emitted = lineno
            target = (match["target"] or match["bare"] or "").strip()
            child = resolve_input_path(root_path.parent, target, child_dir=path.parent, macros=macros)
            if child is None or child in active:
                if unresolved_inputs is not None:
                    unresolved_inputs.append({"file": str(path), "line": lineno, "target": target})
            else:
                visit(child)
        out.extend((path, i + 1, lines[i]) for i in range(emitted, len(lines)))
        active.remove(path)

    visit(root_path)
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
    scanned: set[Path] = set()
    unresolved: list[dict] = []
    lines = expand_tex(main_path, scanned, unresolved_inputs=unresolved)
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
        slines = expand_tex(sp, scanned, unresolved_inputs=unresolved)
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

    if mode == "submission":
        for item in unresolved:
            issues.append({
                "check": "unresolved_input", "file": item["file"], "line": item["line"],
                "detail": item["target"],
            })
    return {
        "ok": len(issues) == 0,
        "mode": mode,
        "main": str(main_path.resolve()),
        "files_scanned": len(scanned),
        "unresolved_inputs": unresolved,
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
            f"author_comments={report['author_comments']} unresolved_inputs={len(report['unresolved_inputs'])} "
            f"issues={report['issue_count']}"
        )
        if report["mode"] == "working":
            for item in report["unresolved_inputs"]:
                print(f"  - unresolved_input ({item['file']}:{item['line']}): {item['target']}")
        for item in report["issues"]:
            print(f"  - {item['check']} ({item['file']}:{item['line']}): {item['detail']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
