"""Exercise the manuscript coverage check with synthetic study records."""

import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/paper-writing/scripts/check_coverage.py"


class CoverageTests(unittest.TestCase):
    def check(self, data, *claims, path="-"):
        return subprocess.run(
            [sys.executable, "-B", SCRIPT, path, *["--expect=" + claim for claim in claims]],
            input=data, text=True, capture_output=True, timeout=5,
        )

    def test_caption_from_saved_decision_case(self):
        cases = json.loads((ROOT / "evals/cases.json").read_text(encoding="utf-8"))
        study = next(c for c in cases if c["id"] == "c077")
        records = next(o["content"] for o in study["observations"] if o["source"] == "run records")
        data = io.StringIO()
        writer = csv.writer(data)
        writer.writerow(["case", "setup", "recovery", "replay.ran", "replay.ok"])
        for r in records:
            writer.writerow([r["case"], r["setup"], r["recovery"], bool(r["steps"]), r["valid"]])

        run = self.check(data.getvalue(), "cases=4", "setup.observed=4", "recovery.observed=4",
                         "replay.ran=4", "replay.passed=3")
        self.assertEqual(run.returncode, 1, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["mismatches"], {
            "recovery.observed": {"expected": 4, "actual": 3},
            "replay.ran": {"expected": 4, "actual": 3},
            "replay.passed": {"expected": 3, "actual": 2},
        })
        self.assertEqual(report["counts"]["recovery.missing"], 1)
        self.assertEqual(report["counts"]["replay.failed"], 1)
        self.assertEqual(report["counts"]["replay.skipped_ok"], 1)

    def test_file_input_and_nonadjacent_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "study.csv"
            path.write_text("case,test.ok,score,test.ran\na,,n/a,n/a\nb,,-1e-6,false\n"
                            "c,true,0,true\nd,false,,false\n", encoding="utf-8-sig")
            run = self.check(None, "cases=4", "test.passed=1", "score.observed=2", path=path)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {
            "counts": {
                "cases": 4, "score.observed": 2, "score.missing": 1, "score.inapplicable": 1,
                "test.ran": 1, "test.passed": 1, "test.failed": 0, "test.skipped": 2,
                "test.skipped_ok": 0, "test.inapplicable": 1, "test.applicable": 3,
            },
            "mismatches": {},
        })

    def test_missing_row_and_no_observations(self):
        run = self.check("case,x\na,\nb,n/a\n", "cases=3", "x.observed=0")
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(json.loads(run.stdout)["mismatches"], {"cases": {"expected": 3, "actual": 2}})

    def test_malformed_data_yields_no_report(self):
        for data in ("", "case\na\n", "case,x\n", "case,x,x\na,1,2\n", "case,\na,1\n",
                     "case,x\n,1\n", "case,x\na,1\n a ,2\n", "case,x\na\n", "case,x\na,1,2\n",
                     "case,x\na,NaN\n", "case,x\na,Inf\n", "case,x\na,true\n", 'case,x\na,"3\n',
                     "case,x\na,_1\n", "case,x=1\na,1\n",
                     "case,x.ok\na,true\n", "case,x.ran,y.ok\na,true,true\n",
                     "case,x,x.ran,x.ok\na,0,true,true\n", "case,x.ran,x.ok\na,,true\n",
                     "case,x.ran,x.ok\na,true,\n", "case,x.ran,x.ok\na,n/a,true\n"):
            with self.subTest(data=data):
                run = self.check(data)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertEqual(run.stdout, "")

    def test_unknown_malformed_and_duplicate_expectations_are_errors(self):
        for claims in (("x=1",), ("cases=-1",), ("cases",), ("cases=1", "cases=2")):
            with self.subTest(claims=claims):
                run = self.check("case,x\na,0\n", *claims)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertEqual(run.stdout, "")
