#!/usr/bin/env python3
"""Compare saved GitHub file records with a local diff and check proposed review anchors."""

import argparse
import json
from pathlib import Path
import re


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def positions(patch):
    """Map each commentable (side, line) to its hunk and position in the patch."""
    if not isinstance(patch, str) or not patch:
        raise ValueError("no patch exposed for inline comment")
    locations = {}
    hunk = old = new = old_end = new_end = 0
    for index, row in enumerate(patch.removesuffix("\n").split("\n")):
        header = HUNK.match(row)
        if header:
            if (old, new) != (old_end, new_end):
                raise ValueError("incomplete diff hunk")
            hunk += 1
            old, new = int(header[1]), int(header[3])
            old_end = old + int(header[2] or "1")
            new_end = new + int(header[4] or "1")
        elif row.startswith("\\ No newline at end of file"):
            continue
        elif not hunk or not row or row[0] not in " +-":
            raise ValueError("invalid patch line")
        else:
            key = ("LEFT", old) if row[0] == "-" else ("RIGHT", new)
            if key in locations:
                raise ValueError("overlapping diff hunks")
            locations[key] = (hunk, index)
            old += row[0] != "+"
            new += row[0] != "-"
    if not hunk or (old, new) != (old_end, new_end):
        raise ValueError("incomplete diff hunk")
    return locations


def anchor(locations, comment, prefix=""):
    side, line = comment[prefix + "side"], comment[prefix + "line"]
    if type(line) is not int or line < 1 or (side, line) not in locations:
        raise ValueError(f"line outside exposed diff: {side} {line}")
    return locations[side, line]


def check_payload(files, payload, head, body_findings=None):
    if not head or not re.fullmatch(r"[a-f0-9]{40}", head) or head != payload["commit_id"]:
        raise ValueError("review commit must equal the verified full head SHA")
    body = payload["body"]
    if re.findall(r"<!-- gh-review-pr:sha=(.*?) -->", body) != [head]:
        raise ValueError("expected exactly one matching review head marker")
    findings = re.findall(r"<!-- gh-review-pr:finding=(.*?) -->", body)
    if len(set(findings)) != len(findings) or any(not slug.strip() for slug in findings):
        raise ValueError("empty or duplicate finding marker")
    if body_findings is not None and sorted(body_findings) != sorted(findings):
        raise ValueError("body finding markers do not match the review inventory")
    comments = payload["comments"]
    if not isinstance(comments, list):
        raise ValueError("expected an inline comment array")
    by_path = {}
    for index, comment in enumerate(comments, 1):
        path = comment["path"]
        if path not in files:
            raise ValueError(f"comment {index} path missing from PR: {path!r}")
        try:
            if path not in by_path:
                by_path[path] = positions(files[path].get("patch"))
            locations = by_path[path]
            end = anchor(locations, comment)
            if "start_line" in comment or "start_side" in comment:
                start = anchor(locations, comment, "start_")
                if start[0] != end[0] or start[1] >= end[1]:
                    raise ValueError("invalid multiline range")
        except (KeyError, ValueError) as error:
            raise ValueError(f"comment {index} on {path!r}: {error}") from error
    return len(comments)


def compare(records, names, count):
    if count < 0 or count > 3000:
        raise ValueError("changedFiles outside the GitHub file endpoint's range")
    files = {}
    remote = set()
    for record in records:
        path = record["filename"]
        if not isinstance(path, str) or not path or path in files:
            raise ValueError("invalid or duplicate GitHub filename")
        files[path] = record
        remote.add(path)
        if record["status"] not in {"added", "removed", "modified", "renamed", "copied", "changed", "unchanged"}:
            raise ValueError("unknown GitHub file status")
        if record["status"] == "renamed":
            previous = record["previous_filename"]
            if not isinstance(previous, str) or not previous or previous == path:
                raise ValueError("missing or invalid rename source")
            remote.add(previous)
    if len(files) != count:
        raise ValueError(f"expected {count} GitHub files, got {len(files)}")
    if names and not names.endswith(b"\0"):
        raise ValueError("local paths must use git diff -z")
    local = names.decode("utf-8").split("\0")[:-1]
    if "" in local or len(set(local)) != len(local):
        raise ValueError("empty or duplicate local filename")
    return files, {"github_files": count, "only_local": sorted(set(local) - remote),
                   "only_github": sorted(remote - set(local))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=Path, required=True, help="paginated pulls/N/files JSONL")
    parser.add_argument("--count", type=int, required=True, help="independent PR changedFiles count")
    parser.add_argument("--names", type=Path, required=True, help="git diff --no-renames --name-only -z output")
    parser.add_argument("--payload", type=Path, help="proposed review JSON")
    parser.add_argument("--head", help="verified full SHA, required with --payload")
    parser.add_argument("--body-findings", nargs="*", metavar="SLUG",
                        help="expected body-only finding slugs from the review inventory")
    args = parser.parse_args()
    try:
        with args.files.open(encoding="utf-8") as handle:
            files, report = compare((json.loads(line) for line in handle), args.names.read_bytes(), args.count)
        if report["only_github"] or report["only_local"]:
            print(json.dumps(report, indent=2))
            return 1
        if args.payload:
            payload = json.loads(args.payload.read_text(encoding="utf-8"))
            report["anchors_checked"] = check_payload(files, payload, args.head, args.body_findings)
            if args.body_findings is not None:
                report["body_findings_checked"] = len(args.body_findings)
        elif args.head or args.body_findings is not None:
            parser.error("--head and --body-findings require --payload")
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as error:
        parser.error(f"invalid review evidence: {error}")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
