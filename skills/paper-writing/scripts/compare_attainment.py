#!/usr/bin/env python3
"""Compare two cumulative counts of targets reached by an inclusive cutoff.

Supply CSV columns case,left,right with one row per paired case. For each
method give the first hit time on the same clock, or leave the cell empty
for a confirmed miss. Verify targets, tolerances and coverage before export.
Output times are decimal strings to preserve the ordering of close events.
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from typing import TextIO


def timestamp(raw: str) -> Decimal:
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f"Invalid timestamp {raw!r}") from None
    if not value.is_finite() or value < 0:
        raise ValueError(f"Expected a finite nonnegative timestamp, got {raw!r}")
    return value


def compare(stream: TextIO, cutoff: Decimal) -> dict:
    rows = csv.reader(stream, strict=True)
    if next(rows, None) != ["case", "left", "right"]:
        raise ValueError("Expected CSV header case,left,right")
    cases = set()
    events = defaultdict(lambda: [0, 0])
    late = [0, 0]
    for row in rows:
        if len(row) != 3 or not row[0].strip() or row[0].strip() in cases:
            raise ValueError(f"Expected a unique case and two time fields at line {rows.line_num}")
        cases.add(row[0].strip())
        for side, raw in enumerate(row[1:]):
            if raw == "":
                continue
            time = timestamp(raw)
            if time <= cutoff:
                events[time][side] += 1
            else:
                late[side] += 1
    if not cases:
        raise ValueError("No paired cases")

    left = right = 0
    changes = []
    for time, (add_left, add_right) in sorted(events.items()):
        # Apply simultaneous events together so row order cannot create a lead.
        left += add_left
        right += add_right
        leader = "tie" if left == right else "left" if left > right else "right"
        if not changes or changes[-1]["leader"] != leader:
            changes.append({"time": str(time), "left": left, "right": right, "leader": leader})
    return {
        "cases": len(cases),
        "cutoff": str(cutoff),
        "by_cutoff": {"left": left, "right": right},
        "after_cutoff": {"left": late[0], "right": late[1]},
        "changes": changes,
        "strict_lead_through_cutoff": changes[-1] if left != right else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hits", type=Path)
    parser.add_argument("--cutoff", required=True)
    args = parser.parse_args()
    try:
        with args.hits.open(encoding="utf-8-sig", newline="") as stream:
            print(json.dumps(compare(stream, timestamp(args.cutoff)), indent=2))
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
