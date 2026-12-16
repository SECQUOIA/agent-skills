#!/usr/bin/env python3
"""Count the observations and completed checks behind a reported result.

Supply a CSV with a unique case per row. Each measure holds a finite number,
a blank for a missing value or n/a for an inapplicable case. For a check use
paired NAME.ran and NAME.ok columns. Derive ran from execution evidence and
ok from the recorded result. A completed check requires true or false in ok.
A skipped check has ran=false and may have a blank ok or a stored flag.
skipped_ok counts the subset of skips with a positive flag. Use n/a in ran
and a blank ok when the check does not apply.

Use --expect cases=4 --expect lift.observed=3 --expect replay.passed=2
to compare reported counts. Exit 1 indicates disagreement, 2 invalid input.
Verify the case roster and selection rules separately.
"""

from __future__ import annotations

import argparse
import csv
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sys
from typing import TextIO


def coverage(stream: TextIO) -> dict[str, int]:
    rows = csv.reader(stream, strict=True)
    header = next(rows, [])
    if (len(header) < 2 or header[0] != "case" or len(set(header)) != len(header)
            or any(not key or "=" in key or key.strip() != key for key in header)):
        raise ValueError("Expected case followed by unique, nonempty column names")
    measures = [key for key in header[1:] if "." not in key]
    checks = [key[:-4] for key in header if key.endswith(".ran")]
    paired = {name + suffix for name in checks for suffix in (".ran", ".ok")}
    if (not all(checks) or set(checks).intersection(measures)
            or set(header[1:]) != set(measures) | paired):
        raise ValueError("Reserve dots for paired NAME.ran and NAME.ok columns with a distinct name")

    counts = {}
    for name in measures:
        for category in ("observed", "missing", "inapplicable"):
            counts[f"{name}.{category}"] = 0
    for name in checks:
        for category in ("ran", "passed", "failed", "skipped", "skipped_ok", "inapplicable"):
            counts[f"{name}.{category}"] = 0
    cases = set()
    for row in rows:
        if len(row) != len(header) or not row[0].strip() or row[0].strip() in cases:
            raise ValueError(f"Expected a unique case and {len(header)} fields at line {rows.line_num}")
        cases.add(row[0].strip())
        fields = dict(zip(header, row))
        for name in measures:
            value = fields[name]
            if value == "":
                counts[f"{name}.missing"] += 1
            elif value == "n/a":
                counts[f"{name}.inapplicable"] += 1
            else:
                try:
                    finite = "_" not in value and Decimal(value).is_finite()
                except InvalidOperation:
                    finite = False
                if not finite:
                    raise ValueError(f"Invalid measurement for {name} at line {rows.line_num}")
                counts[f"{name}.observed"] += 1
        for name in checks:
            ran, ok = fields[f"{name}.ran"].lower(), fields[f"{name}.ok"].lower()
            if ran == "true" and ok in ("true", "false"):
                counts[f"{name}.ran"] += 1
                counts[f"{name}.passed" if ok == "true" else f"{name}.failed"] += 1
            elif ran == "false" and ok in ("", "true", "false"):
                counts[f"{name}.skipped"] += 1
                if ok == "true":
                    counts[f"{name}.skipped_ok"] += 1
            elif ran == "n/a" and ok == "":
                counts[f"{name}.inapplicable"] += 1
            else:
                raise ValueError(f"Invalid execution or result for {name} at line {rows.line_num}")
    if not cases:
        raise ValueError("No cases")
    for name in checks:
        counts[f"{name}.applicable"] = counts[f"{name}.ran"] + counts[f"{name}.skipped"]
    return {"cases": len(cases), **counts}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", help="CSV path or - for stdin")
    parser.add_argument("--expect", action="append", default=[], metavar="COUNT=N")
    args = parser.parse_args()
    try:
        if args.records == "-":
            counts = coverage(sys.stdin)
        else:
            with Path(args.records).open(encoding="utf-8-sig", newline="") as stream:
                counts = coverage(stream)
        expected = {}
        for claim in args.expect:
            key, _, value = claim.partition("=")
            if key not in counts or key in expected or not value.isdecimal():
                raise ValueError(f"Invalid or repeated expectation {claim!r}")
            expected[key] = int(value)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))

    mismatches = {key: {"expected": n, "actual": counts[key]}
                  for key, n in expected.items() if counts[key] != n}
    print(json.dumps({"counts": counts, "mismatches": mismatches}, indent=2))
    return int(bool(mismatches))


if __name__ == "__main__":
    sys.exit(main())
