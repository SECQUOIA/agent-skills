#!/usr/bin/env python3
"""Generate stable resolution markers offline from an unmarked summary and target IDs."""

import argparse
import hashlib
import json
from pathlib import Path
import re


def markers(head, summary, targets):
    if not re.fullmatch(r"[0-9a-f]{40}", head):
        raise ValueError("expected the full lowercase PR head SHA")
    summary = summary.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    if not summary.strip() or re.search(r"<!--\s*gh-arc:", summary, re.I):
        raise ValueError("supply a nonempty summary without resolution markers")
    if not isinstance(targets, list) or not targets:
        raise ValueError("expected a nonempty JSON array of target strings")

    identities = set()
    comments = {}
    roots = {}
    for target in targets:
        if not isinstance(target, str):
            raise ValueError("expected a target string")
        match = re.fullmatch(r"(comment|followup):([1-9][0-9]*)(?::root:([1-9][0-9]*))?", target)
        if match:
            # Follow-up status chooses a reply format, not a different target.
            identity = f"comment:{match[2]}"
            if match[1] == "followup" and not match[3]:
                raise ValueError("followup requires the verified top-level REST ID (:root:ID)")
            comments[match[2]] = match[1]
            roots[match[2]] = match[3] or match[2]
        elif re.fullmatch(r"(?:review|discussion):[1-9][0-9]*(?::[^\r\n]+)?", target) and target == target.strip():
            identity = target
        else:
            raise ValueError(f"invalid target {target!r}")
        if identity in identities:
            raise ValueError(f"duplicate target {identity!r}")
        identities.add(identity)

    payload = json.dumps(["gh-arc-v1", sorted(identities), summary],
                         ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    prefix = f"<!-- gh-arc:sha={head}"
    batch = f"{prefix}:batch={digest}"
    return {
        "batch": digest,
        "summary": f"{batch}:target=summary -->",
        "reply_roots": dict(sorted(roots.items())),
        "replies": {
            key: f"{batch if kind == 'followup' else prefix}:comment={key} -->"
            for key, kind in sorted(comments.items())
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--head", required=True)
    parser.add_argument("--summary", required=True, type=Path, help="unmarked UTF-8 Markdown")
    parser.add_argument("--targets", required=True, type=Path,
                        help="JSON array, e.g. [\"comment:42\",\"followup:9:root:7\",\"review:17:bounds\"]")
    args = parser.parse_args()
    try:
        result = markers(args.head, args.summary.read_text(encoding="utf-8"),
                         json.loads(args.targets.read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
