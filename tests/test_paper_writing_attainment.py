"""Regression tests for the paired time-to-target comparison."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/paper-writing/scripts/compare_attainment.py"


class AttainmentTests(unittest.TestCase):
    def compare(self, rows, cutoff="5"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "hits.csv"
            path.write_text("case,left,right\n" + rows, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", SCRIPT, path, "--cutoff", cutoff],
                text=True, capture_output=True, timeout=5,
            )

    def test_tie_first_lead_reversal_and_lead_through_inclusive_cutoff(self):
        run = self.compare("a,1,2\nb,4,3\nc,4,5\nd,5.00000000000000001,5\ne,,\n")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["cases"], 5)
        self.assertEqual(report["by_cutoff"], {"left": 3, "right": 4})
        self.assertEqual(report["after_cutoff"], {"left": 1, "right": 0})
        self.assertEqual([(e["time"], e["leader"]) for e in report["changes"]], [
            ("1", "left"), ("2", "tie"), ("3", "right"), ("4", "left"), ("5", "right"),
        ])
        self.assertEqual(report["strict_lead_through_cutoff"],
                         {"time": "5", "leader": "right", "left": 3, "right": 4})

    def test_simultaneous_events_never_create_a_transient_lead(self):
        run = self.compare("a,0,2\nb,2.0,0\nc,3,4\n")
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual([e["time"] for e in report["changes"]], ["0", "3", "4"])
        self.assertIsNone(report["strict_lead_through_cutoff"])

    def test_no_hits_by_cutoff(self):
        report = json.loads(self.compare("a,6,\nb,,7\n").stdout)
        self.assertEqual(report["changes"], [])
        self.assertEqual(report["after_cutoff"], {"left": 1, "right": 1})
        self.assertIsNone(report["strict_lead_through_cutoff"])

    def test_malformed_cases_and_invalid_times_do_not_produce_counts(self):
        for rows, cutoff in [("", "1"), ("a,1,2\na,2,3", "2"), (",1,2", "2"),
                             ("a,1", "2"), ("a,-1,2", "1"), ("a,NaN,2", "1"),
                             ("a,1,?", "1"), ("a,1,2", "inf"), ("a,1,2", "-1")]:
            with self.subTest(rows=rows, cutoff=cutoff):
                run = self.compare(rows, cutoff)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertEqual(run.stdout, "")
