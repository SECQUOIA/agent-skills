#!/usr/bin/env python3
"""Check saved gh api graphql --paginate output. Never contact GitHub or write files."""

import argparse
import json
from pathlib import Path
import re


SHA = re.compile(r"[0-9a-f]{40}")
REPO = r"[a-z0-9-]+/[a-z0-9_.-]+"
ISSUE = re.compile(rf"(?:(?:({REPO})?#)|(?:https?://github\.com/({REPO})/issues/))([1-9][0-9]*)\b",
                   re.I)
KEYWORD = re.compile(r"(?<![\w-])(close[sd]?|fix(?:es|ed)?|resolve[sd]?)(?:\s*:\s*|\s+)", re.I)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pages(raw, repo, number, head):
    """Older gh emits adjacent JSON objects, including without intervening newlines."""
    require(re.fullmatch(REPO, repo, re.I) and number > 0 and SHA.fullmatch(head),
            "expected OWNER/REPO, positive PR number and full head SHA")
    decoder = json.JSONDecoder()
    offset = 0
    while offset < len(raw):
        if raw[offset].isspace():
            offset += 1
            continue
        response, offset = decoder.raw_decode(raw, offset)
        require(not response.get("errors"), "GraphQL error or partial response")
        repository = response["data"]["repository"]
        pr = repository["pullRequest"]
        require(repository["nameWithOwner"].lower() == repo.lower()
                and type(pr["number"]) is int and pr["number"] == number
                and pr["headRefOid"] == head, "repository, PR number or head mismatch")
        yield repository, pr


def collect(connections, identifier):
    nodes = []
    cursors = set()
    seen = set()
    total = None
    more = True
    for connection in connections:
        require(more, "unexpected page after last page")
        count = connection["totalCount"]
        require(type(count) is int and count >= 0 and (total is None or count == total),
                "invalid or changing totalCount")
        total = count
        page = connection["nodes"]
        require(isinstance(page, list) and (page or total == 0), "invalid or empty page")
        for node in page:
            key = identifier(node)
            require(isinstance(key, str) and key and key not in seen, "invalid or duplicate node")
            seen.add(key)
            nodes.append(node)
        info = connection["pageInfo"]
        more = info["hasNextPage"]
        require(type(more) is bool, "invalid hasNextPage")
        if more:
            cursor = info["endCursor"]
            require(isinstance(cursor, str) and cursor and cursor not in cursors, "invalid cursor")
            cursors.add(cursor)
    require(not more and len(nodes) == total, "incomplete pagination")
    return nodes


def category(node):
    kind = node["__typename"]
    if kind == "StatusContext":
        require(isinstance(node["context"], str) and node["context"], "missing status name")
        return {"SUCCESS": "passed", "FAILURE": "failed", "ERROR": "failed",
                "EXPECTED": "pending", "PENDING": "pending"}.get(node["state"], "unknown")
    require(kind == "CheckRun" and isinstance(node["name"], str) and node["name"],
            "unknown context type or missing check name")
    if node["status"] in {"REQUESTED", "QUEUED", "IN_PROGRESS", "WAITING", "PENDING"}:
        return "pending" if not node["conclusion"] else "unknown"
    if node["status"] != "COMPLETED":
        return "unknown"
    conclusion = node["conclusion"]
    if conclusion in {"ACTION_REQUIRED", "TIMED_OUT", "CANCELLED", "FAILURE", "STARTUP_FAILURE", "STALE"}:
        return "failed"
    return {"SUCCESS": "passed", "SKIPPED": "skipped", "NEUTRAL": "neutral"}.get(conclusion, "unknown")


def checks(snapshots):
    connections = []
    states = set()
    for _, pr in snapshots:
        [entry] = pr["commits"]["nodes"]
        commit = entry["commit"]
        require(commit["oid"] == pr["headRefOid"], "rollup belongs to another commit")
        rollup = commit["statusCheckRollup"]
        if rollup is None:
            require(len(snapshots) == 1, "rollup disappeared during pagination")
            return {"result": "none_registered", "checks": []}, 1
        states.add(rollup["state"])
        connections.append(rollup["contexts"])
    require(len(states) == 1, "rollup changed during pagination")
    state = states.pop()
    nodes = collect(connections, lambda node: node["id"])
    rows = [dict(node, category=category(node)) for node in nodes]
    if not rows:
        result = "none_registered"
    elif state == "SUCCESS" and all(row["category"] == "passed" for row in rows):
        result = "observed_pass"
    else:
        result = "inspect"
    return {"result": result, "rollup": state, "checks": rows}, int(result != "observed_pass")


def issue_name(match, repo):
    owner = match[1] or match[2] or repo
    return f"{owner.lower()}#{match[3]}"


def closing(snapshots, repo, intended):
    expected = set()
    for ref in intended:
        match = ISSUE.fullmatch(ref)
        require(match, f"invalid intended issue {ref!r}")
        expected.add(issue_name(match, repo))
    first, pr = snapshots[0]
    base = pr["baseRefName"]
    default = first["defaultBranchRef"]["name"]
    require(isinstance(base, str) and base and isinstance(default, str) and default,
            "missing default or base branch")
    links = pr["closingIssuesReferences"]
    for repository, other in snapshots[1:]:
        require(repository["defaultBranchRef"]["name"] == default
                and all(other[key] == pr[key] for key in ("baseRefName", "title", "body", "closingIssuesReferences")),
                "PR metadata changed during pagination")
    linked = set()
    require(isinstance(links["nodes"], list), "missing linked issues")
    for issue in links["nodes"]:
        name = issue["repository"]["nameWithOwner"]
        number = issue["number"]
        require(re.fullmatch(REPO, name, re.I) and type(number) is int and number > 0,
                "invalid linked issue")
        linked.add(f"{name.lower()}#{number}")
    require(type(links["totalCount"]) is int and len(linked) == links["totalCount"] == len(links["nodes"]),
            "incomplete or duplicated closingIssuesReferences")
    nodes = collect((page["commits"] for _, page in snapshots), lambda node: node["commit"]["oid"])
    # Titles can become squash subjects. Keep them distinct from the PR body.
    sources = {"title": pr["title"], "body": pr["body"]}
    for node in nodes:
        commit = node["commit"]
        require(SHA.fullmatch(commit["oid"]), "invalid commit SHA")
        sources[commit["oid"]] = commit["message"]
    require(pr["headRefOid"] in sources, "head absent from commit inventory")
    hits = []
    for source, text in sources.items():
        require(isinstance(text, str), "missing body or commit message")
        for keyword in KEYWORD.finditer(text):
            match = ISSUE.match(text, keyword.end())
            if match:
                hits.append({"source": source, "keyword": keyword[1], "issue": issue_name(match, repo)})
    unexpected = (linked | {hit["issue"] for hit in hits}) - expected
    return {"base": base, "default": default, "commit_count": len(nodes),
            "linked": sorted(linked), "hits": hits, "unexpected": sorted(unexpected)}, int(bool(unexpected))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("checks", "closing"))
    parser.add_argument("snapshot", type=Path, help="saved raw pages from the matching .graphql query")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--intended", action="append", default=[], help="repeat for each intended OWNER/REPO#N")
    args = parser.parse_args()
    try:
        snapshots = list(pages(args.snapshot.read_text(encoding="utf-8"), args.repo, args.pr, args.head))
        require(snapshots, "empty snapshot")
        if args.command == "checks":
            require(not args.intended, "--intended applies only to closing")
            report, status = checks(snapshots)
        else:
            report, status = closing(snapshots, args.repo, args.intended)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.error(f"invalid evidence: {error}")
    print(json.dumps(dict(repo=args.repo, pr=args.pr, head=args.head, **report), indent=2))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
