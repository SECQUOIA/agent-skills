"""Exercise offline PR checks on the raw adjacent JSON pages gh emits."""

from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/gh-workflow-conventions/scripts"
HEAD = "a" * 40
OLDER = "b" * 40
RUN = {"__typename": "CheckRun", "id": "A", "name": "test",
       "status": "COMPLETED", "conclusion": "SUCCESS"}
CONTEXT = {"__typename": "StatusContext", "id": "B", "context": "test",
           "state": "SUCCESS", "status": None}


def connection(nodes, total=None, more=False):
    return {"totalCount": len(nodes) if total is None else total, "nodes": nodes,
            "pageInfo": {"hasNextPage": more, "endCursor": "cursor" if more else None}}


def response(**fields):
    pr = {"number": 7, "headRefOid": HEAD, **fields}
    return {"data": {"repository": {"nameWithOwner": "Lab/Project", "pullRequest": pr,
                                    "defaultBranchRef": {"name": "main"}}}}


def checks(nodes, total=None, more=False, *, state="SUCCESS", oid=HEAD, **fields):
    rollup = None if nodes is None else {"state": state, "contexts": connection(nodes, total, more)}
    return response(commits={"nodes": [{"commit": {"oid": oid, "statusCheckRollup": rollup}}]}, **fields)


def closing(message, *, oid=HEAD, total=1, more=False, body="", base="main", linked=()):
    commits = connection([{"commit": {"oid": oid, "message": message}}], total, more)
    issues = [{"number": number, "repository": {"nameWithOwner": repo}} for repo, number in linked]
    return response(title="Example PR", body=body, baseRefName=base, commits=commits,
                    closingIssuesReferences={"totalCount": len(issues), "nodes": issues})


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.script = shutil.copytree(SCRIPTS, self.root / "installed scripts") / "pr_evidence.py"

    def evaluate(self, command, pages, expected=0, *extra):
        data = pages if isinstance(pages, str) else "".join(map(json.dumps, pages))
        snapshot = self.root / "saved input"
        snapshot.write_text(data)
        result = subprocess.run([sys.executable, "-B", self.script, command, snapshot,
                                 "--repo", "lab/project", "--pr", "7", "--head", HEAD, *extra],
                                cwd=self.root, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        self.assertEqual(snapshot.read_text(), data)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["installed scripts", "saved input"])
        if expected == 2:
            self.assertFalse(result.stdout)
            self.assertNotIn("Traceback", result.stderr)
            return
        report = json.loads(result.stdout)
        self.assertEqual(report["head"], HEAD)
        return report

    def test_paginated_mixed_rollup_retains_duplicate_names_and_null_status(self):
        report = self.evaluate("checks", [checks([RUN], 2, True), checks([CONTEXT], 2)])
        self.assertEqual(report["result"], "observed_pass")
        self.assertEqual([(row["id"], row["category"]) for row in report["checks"]],
                         [("A", "passed"), ("B", "passed")])

    def test_not_a_pass(self):
        for node, category in (
            (dict(CONTEXT, state="FAILURE"), "failed"),
            (dict(CONTEXT, state="ERROR"), "failed"),
            (dict(CONTEXT, state="EXPECTED"), "pending"),
            (dict(CONTEXT, state="FUTURE"), "unknown"),
            (dict(RUN, status="IN_PROGRESS", conclusion=None), "pending"),
            (dict(RUN, conclusion=None), "unknown"),
            (dict(RUN, conclusion="NEUTRAL"), "neutral"),
            (dict(RUN, conclusion="SKIPPED"), "skipped"),
            (dict(RUN, conclusion="CANCELLED"), "failed"),
        ):
            with self.subTest(node=node):
                report = self.evaluate("checks", [checks([node])], 1)
                self.assertEqual(report["checks"][0]["category"], category)
        for nodes in (None, []):
            report = self.evaluate("checks", [checks(nodes)], 1)
            self.assertEqual(report["result"], "none_registered")
        self.evaluate("checks", [checks([RUN], state="PENDING")], 1)

    def test_invalid_or_incomplete_evidence_never_passes(self):
        first = checks([RUN], 2, True)
        wrong_repo = checks([RUN])
        wrong_repo["data"]["repository"]["nameWithOwner"] = "other/project"
        for pages in (
            "", "{", "null", [wrong_repo], [checks([RUN], number=8)],
            [checks([RUN], oid=OLDER)], [checks([RUN], headRefOid=OLDER)],
            # An internally consistent green snapshot can still be for another head.
            [checks([RUN], oid=OLDER, headRefOid=OLDER)],
            [dict(checks([RUN]), errors=[{"message": "partial"}])],
            [first], [checks([RUN], total=2)], [first, checks([RUN], 2)],
            [first, checks([CONTEXT], 2, headRefOid=OLDER)],
            [first, checks([CONTEXT], 2, headRefOid=OLDER, oid=OLDER)],
            [first, checks([CONTEXT], 2, state="PENDING")],
            [checks([RUN]), checks([CONTEXT])], [first, checks([CONTEXT], 1)],
        ):
            with self.subTest(pages=pages):
                self.evaluate("checks", pages, 2)

    def test_commit_only_cross_repo_and_manual_links_preserve_identity_and_source(self):
        fields = dict(body="Closes: #4, RESOLVED lab/OTHER#4", linked=[("Lab/Project", 4), ("else/x", 9)])
        pages = [closing("migrated\n\nFiXeS #5", oid=OLDER, total=2, more=True, **fields),
                 closing("close https://github.com/Lab/Project/issues/8", total=2, **fields)]
        result = self.evaluate("closing", pages, 1, "--intended", "#4")
        self.assertEqual(result["unexpected"], ["else/x#9", "lab/other#4", "lab/project#5", "lab/project#8"])
        self.assertEqual(result["commit_count"], 2)
        self.assertEqual([hit["source"] for hit in result["hits"]], ["body", "body", OLDER, HEAD])
        self.assertEqual(result["hits"][2]["issue"], "lab/project#5")
        self.evaluate("closing", pages, 0, "--intended", "LAB/Project#4", "--intended", "else/x#9",
                      "--intended", "#8", "--intended", "#5", "--intended", "lab/other#4")

    def test_closing_word_boundaries_fenced_text_and_nondefault_target(self):
        result = self.evaluate("closing", [closing("Refs #1, prefixes #2, fixed-width #3, #4")])
        self.assertFalse(result["hits"])
        report = self.evaluate("closing", [closing("~~~\nfixed #9\n~~~", base="next")], 1)
        self.assertEqual(report["base"], "next")
        self.assertEqual(report["unexpected"], ["lab/project#9"])
        squash = closing("")
        squash["data"]["repository"]["pullRequest"]["title"] = "Fix #27"
        report = self.evaluate("closing", [squash], 1)
        self.assertEqual(report["hits"][0]["source"], "title")

    def test_closing_rejects_missing_head_truncated_links_and_mixed_pages(self):
        missing = closing("")
        missing["data"]["repository"]["pullRequest"]["closingIssuesReferences"]["totalCount"] = 1
        for pages in ([missing], [closing("", oid=OLDER)], [closing("", total=3)],
                      [closing("", oid=OLDER, total=2, more=True), closing("", total=2, body="edit")]):
            self.evaluate("closing", pages, 2)


if __name__ == "__main__":
    unittest.main()
