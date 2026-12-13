"""Check review evidence with filenames and line numbers that cannot be interchanged."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/gh-review-pr/scripts/check_review.py"
HEAD = "a" * 40
MARKER = f"<!-- gh-review-pr:sha={HEAD} -->"
PATCH = "@@ -2,2 +4,3 @@ code\n-old\n+first\n+second\n context\n@@ -12 +15 @@\n-last\n+end\n\\ No newline at end of file"
FILES = [{"filename": "new\nname", "previous_filename": "old", "status": "renamed", "patch": PATCH},
         {"filename": "binary", "status": "added"}]
NAMES = b"binary\0old\0new\nname\0"
COMMENT = {"path": "new\nname", "side": "RIGHT", "line": 5, "body": "Example."}


class ReviewTests(unittest.TestCase):
    def run_check(self, *, records=FILES, paths=NAMES, count=2, comments=None,
                  commit=HEAD, body=MARKER, expected=0, body_findings=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "files").write_text("".join(json.dumps(item) + "\n" for item in records))
            (root / "paths").write_bytes(paths)
            command = [sys.executable, "-B", SCRIPT, "--files", "files", "--names", "paths",
                       "--count", str(count)]
            if comments is not None:
                payload = {"commit_id": commit, "event": "COMMENT", "body": body, "comments": comments}
                (root / "review").write_text(json.dumps(payload))
                command.extend(["--payload", "review", "--head", HEAD])
            if body_findings is not None:
                command.extend(["--body-findings", *body_findings])
            result = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
            self.assertNotIn("Traceback", result.stderr)
            if expected == 2:
                self.assertFalse(result.stdout)
                return result.stderr
            return json.loads(result.stdout)

    def test_compare_renames_count_and_names_including_newlines(self):
        self.assertEqual(self.run_check(), {"github_files": 2, "only_github": [], "only_local": []})
        mismatch = self.run_check(paths=NAMES.replace(b"old", b"other"), expected=1)
        self.assertEqual(mismatch["only_github"], ["old"])
        self.assertEqual(mismatch["only_local"], ["other"])
        self.run_check(count=3001, expected=2)
        self.run_check(count=3, expected=2)
        self.run_check(paths=NAMES[:-1], expected=2)
        self.run_check(records=[FILES[0], FILES[0]], expected=2)
        self.run_check(records=[dict(FILES[0], previous_filename=None), FILES[1]], expected=2)

    def test_anchors_use_the_exposed_hunk_side_and_range(self):
        valid = [dict(COMMENT, start_side="RIGHT", start_line=4),
                 dict(COMMENT, side="LEFT", line=2), dict(COMMENT, line=6), dict(COMMENT, line=15)]
        self.assertEqual(self.run_check(comments=valid)["anchors_checked"], 4)
        for changes in ({"side": "LEFT", "line": 3}, {"line": 2}, {"line": 10}, {"line": True},
                        {"start_side": "RIGHT", "start_line": 4, "line": 15},
                        {"start_side": "RIGHT", "start_line": 6}, {"start_line": 4},
                        {"path": "old"}, {"path": "binary"}):
            with self.subTest(changes=changes):
                self.assertIn("comment 1", self.run_check(comments=[dict(COMMENT, **changes)], expected=2))
        truncated = dict(FILES[0], patch="@@ -2,2 +4,3 @@\n-old\n+first\n+second")
        self.assertIn("incomplete diff", self.run_check(
            records=[truncated, FILES[1]], comments=[COMMENT], expected=2))

    def test_body_markers_match_the_independent_inventory(self):
        body = MARKER + "\n<!-- gh-review-pr:finding=scale -->\n<!-- gh-review-pr:finding=rename -->"
        checked = self.run_check(comments=[], body=body, body_findings=["rename", "scale"])
        self.assertEqual(checked["body_findings_checked"], 2)
        self.run_check(comments=[COMMENT], body_findings=[])
        for expected in ([], ["scale"], ["scale", "scale"], ["scale", "rename", "corrupt"]):
            self.assertIn("inventory", self.run_check(
                comments=[], body=body, body_findings=expected, expected=2))
        self.run_check(body_findings=[], expected=2)

    def test_exact_head_and_finding_markers_even_without_inline_comments(self):
        finding = "\n<!-- gh-review-pr:finding=wrong-scale -->"
        self.run_check(comments=[], body=MARKER + finding)
        self.run_check(comments=[], commit="b" * 40, expected=2)
        for body in ("", MARKER + MARKER, MARKER.replace(HEAD, "c" * 40), MARKER + 2 * finding):
            self.run_check(comments=[], body=body, expected=2)


if __name__ == "__main__":
    unittest.main()
