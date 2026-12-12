"""Fixed marker compatibility and duplicate-prevention checks through the public CLI."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1] / "skills/gh-address-review-comments"
HEAD = "ab" * 20
BATCH = "7c79e1d8011219301e63561653395a0915b507fe5c1514eebeca4bac2e1f08f3"
TARGETS = ["review:7:bounds", "comment:123", "followup:9"]
BODY = "Résumé  \nDone."


class ResolutionMarkerTests(unittest.TestCase):
    def run_cli(self, targets=TARGETS, body=BODY, head=HEAD, expected=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = shutil.copytree(SKILL, root / "copy") / "scripts/resolution_markers.py"
            (root / "targets.json").write_text(json.dumps(targets))
            (root / "summary.md").write_bytes(body.encode())
            result = subprocess.run(
                [sys.executable, "-B", script, "--head", head, "--summary", "summary.md",
                 "--targets", "targets.json"], cwd=root, capture_output=True, text=True, timeout=5,
            )
            self.assertEqual(result.returncode, expected, result.stderr)
            self.assertEqual((root / "summary.md").read_bytes(), body.encode())
            if expected:
                self.assertFalse(result.stdout)
                self.assertNotIn("Traceback", result.stderr)
                return
            return json.loads(result.stdout)

    def test_known_digest_and_marker_formats(self):
        result = self.run_cli()
        self.assertEqual(result, {
            "batch": BATCH,
            "summary": f"<!-- gh-arc:sha={HEAD}:batch={BATCH}:target=summary -->",
            "replies": {
                "123": f"<!-- gh-arc:sha={HEAD}:comment=123 -->",
                "9": f"<!-- gh-arc:sha={HEAD}:batch={BATCH}:comment=9 -->",
            },
        })
        self.assertEqual(self.run_cli(TARGETS[::-1], "Résumé  \r\nDone.\r\n\r\n"), result)
        regular = self.run_cli([*TARGETS[:-1], "comment:9"])
        self.assertEqual(regular["batch"], BATCH)
        self.assertNotEqual(regular["replies"]["9"], result["replies"]["9"])

    def test_identity_and_markdown_are_significant(self):
        self.assertNotEqual(self.run_cli(body="Résumé\nDone.")["batch"], BATCH)
        self.assertNotEqual(self.run_cli([*TARGETS, "discussion:8"])["batch"], BATCH)
        self.assertEqual(self.run_cli(["review:11:Blocking: missing gate"])["replies"], {})
        self.assertIn("cd" * 20, self.run_cli(head="cd" * 20)["summary"])

    def test_reject_missing_ambiguous_and_duplicate_inputs(self):
        for targets in ([], {}, [12], ["comment:0"], ["comment:01"], ["comment:node"],
                        ["review:1:"], ["discussion:2", "discussion:2"],
                        ["comment:3", "followup:3"]):
            with self.subTest(targets=targets):
                self.run_cli(targets, expected=2)
        self.run_cli(head="abc", expected=2)
        self.run_cli(body="\t\n", expected=2)
        self.run_cli(body=f"{BODY}\n<!-- gh-arc:sha={HEAD}:comment=9 -->", expected=2)


if __name__ == "__main__":
    unittest.main()
