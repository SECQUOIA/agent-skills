#!/usr/bin/env python3
"""Verify pinned Julia release tag, tree, registry, and manifest evidence offline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any

try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
GITHUB_REPO_RE = re.compile(
    r"^(?:https?://github\.com/|ssh://git@github\.com/|git@github\.com:)?([^/\s]+/[^/\s]+?)(?:\.git)?/*$",
    re.IGNORECASE,
)


def _strip_toml_comment(line: str) -> str:
    in_quote: str | None = None
    escaped = False
    for index, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quote == '"' and ch == "\\":
            escaped = True
        elif in_quote is not None:
            if ch == in_quote:
                in_quote = None
        elif ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            return line[:index]
    return line


def _parse_toml_key_path(raw: str) -> list[str]:
    parts: list[str] = []
    index = 0
    length = len(raw)
    while index < length:
        while index < length and raw[index].isspace():
            index += 1
        if index >= length:
            break
        if raw[index] in ('"', "'"):
            quote = raw[index]
            index += 1
            buf: list[str] = []
            while index < length and raw[index] != quote:
                if quote == '"' and raw[index] == "\\" and index + 1 < length:
                    index += 1
                buf.append(raw[index])
                index += 1
            if index >= length or raw[index] != quote:
                raise ValueError(f"unterminated quoted TOML key: {raw!r}")
            index += 1
            parts.append("".join(buf))
        else:
            start = index
            while index < length and raw[index] not in ". \t":
                index += 1
            parts.append(raw[start:index])
        while index < length and raw[index].isspace():
            index += 1
        if index < length:
            if raw[index] != ".":
                raise ValueError(f"invalid TOML key path: {raw!r}")
            index += 1
    if not parts:
        raise ValueError(f"empty TOML key path: {raw!r}")
    return parts


def _parse_toml_value(raw: str) -> Any:
    value = raw.strip()
    if not value:
        raise ValueError("empty TOML value")
    if value == "true":
        return True
    if value == "false":
        return False
    if value.startswith('"') and value.endswith('"'):
        return json.loads(value)
    if value.startswith("'") and value.endswith("'") and len(value) >= 2:
        return value[1:-1]
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        items: list[Any] = []
        buf: list[str] = []
        in_quote: str | None = None
        escaped = False
        depth = 0
        for ch in inner:
            if escaped:
                buf.append(ch)
                escaped = False
                continue
            if in_quote == '"' and ch == "\\":
                buf.append(ch)
                escaped = True
            elif in_quote is not None:
                buf.append(ch)
                if ch == in_quote:
                    in_quote = None
            elif ch in ('"', "'"):
                in_quote = ch
                buf.append(ch)
            elif ch == "[":
                depth += 1
                buf.append(ch)
            elif ch == "]":
                depth -= 1
                buf.append(ch)
            elif ch == "," and depth == 0:
                piece = "".join(buf).strip()
                if piece:
                    items.append(_parse_toml_value(piece))
                buf = []
            else:
                buf.append(ch)
        piece = "".join(buf).strip()
        if piece:
            items.append(_parse_toml_value(piece))
        return items
    if re.fullmatch(r"[+-]?\d+", value):
        return int(value)
    raise ValueError(f"unsupported TOML value in fallback parser: {value!r}")


def _fallback_loads_toml(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = _strip_toml_comment(lines[index]).strip()
        index += 1
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            keys = _parse_toml_key_path(line[2:-2])
            target = root
            for key in keys[:-1]:
                target = target.setdefault(key, {})
            bucket = target.setdefault(keys[-1], [])
            if not isinstance(bucket, list):
                raise ValueError(f"TOML array-of-tables conflicts with {keys[-1]!r}")
            entry: dict[str, Any] = {}
            bucket.append(entry)
            current = entry
            continue
        if line.startswith("[") and line.endswith("]"):
            keys = _parse_toml_key_path(line[1:-1])
            target = root
            for key in keys:
                child = target.setdefault(key, {})
                if not isinstance(child, dict):
                    raise ValueError(f"TOML table conflicts with {key!r}")
                target = child
            current = target
            continue
        if "=" not in line:
            raise ValueError(f"invalid TOML line: {line!r}")
        lhs, rhs = line.split("=", 1)
        rhs = rhs.strip()
        while rhs.startswith("[") and rhs.count("[") > rhs.count("]") and index < len(lines):
            rhs += " " + _strip_toml_comment(lines[index]).strip()
            index += 1
        keys = _parse_toml_key_path(lhs.strip())
        target = current
        for key in keys[:-1]:
            target = target.setdefault(key, {})
        target[keys[-1]] = _parse_toml_value(rhs)
    return root


def load_toml(path: Path, label: str) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read {label} ({path}): {exc}") from exc
    try:
        data = tomllib.loads(raw) if tomllib is not None else _fallback_loads_toml(raw)
    except Exception as exc:
        raise ValueError(f"invalid TOML in {label} ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} must decode to a TOML table")
    return data


def load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON {label} ({path}): {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} must be a JSON object")
    return data


def normalize_sha1(value: str, label: str) -> str:
    cleaned = value.strip()
    if not SHA1_RE.fullmatch(cleaned):
        raise ValueError(f"{label} must be a 40-character lowercase SHA-1 hex digest")
    return cleaned


def normalize_repo(value: str, label: str) -> str:
    match = GITHUB_REPO_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"{label} must be an OWNER/REPO or GitHub URL: {value!r}")
    owner, name = match.group(1).split("/", 1)
    if not owner or not name or "/" in name:
        raise ValueError(f"invalid repository identifier in {label}: {value!r}")
    return f"{owner}/{name}".lower()


def normalize_subdir(value: str | None, label: str = "--subdir") -> str | None:
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        return None
    if "\\" in raw or raw.startswith("/"):
        raise ValueError(f"{label} must be a relative POSIX path without backslashes: {value!r}")
    parts = raw.rstrip("/").split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"{label} contains unsafe or empty path segment: {value!r}")
    return "/".join(parts)


def parse_ls_remote_tags(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"cannot read ls-remote tags file ({path}): {exc}") from exc
    refs: dict[str, str] = {}
    for line_no, raw in enumerate(lines, 1):
        stripped = raw.strip()
        if not stripped:
            continue
        parts = stripped.split()
        if len(parts) != 2 or not SHA1_RE.fullmatch(parts[0]):
            raise ValueError(f"malformed ls-remote line {line_no}: {raw!r}")
        oid, ref = parts
        if ref in refs:
            raise ValueError(f"duplicate ref in ls-remote output: {ref}")
        refs[ref] = oid
    return refs


def manifest_entries(manifest: dict[str, Any], name: str, uuid: str) -> list[dict[str, Any]]:
    fmt = manifest.get("manifest_format")
    if fmt is not None:
        if not isinstance(fmt, str) or not fmt.startswith("2."):
            raise ValueError(f"unsupported manifest_format: {fmt!r}")
        deps = manifest.get("deps")
        if not isinstance(deps, dict):
            raise ValueError("Manifest.toml (format 2.0) is missing [deps]")
        bucket = deps.get(name)
    else:
        bucket = manifest.get(name)
    if bucket is None:
        return []
    if not isinstance(bucket, list) or any(not isinstance(item, dict) for item in bucket):
        raise ValueError(f"Manifest.toml entry for {name!r} is malformed")
    return [
        item for item in bucket
        if isinstance(item.get("uuid"), str) and item["uuid"].lower() == uuid.lower()
    ]


def verify(args: argparse.Namespace) -> dict[str, Any]:
    if args.mode == "general":
        if args.registry_versions is None:
            raise ValueError("--registry-versions is required for --mode general")
    else:
        if args.registry_versions is not None or args.registry_package is not None:
            raise ValueError("--registry-versions and --registry-package are only valid with --mode general")
        if not args.repo:
            raise ValueError("--repo is required for --mode url")
    if args.registry_package is not None and not args.repo:
        raise ValueError("--repo is required when --registry-package is supplied")

    release_commit = normalize_sha1(args.release_commit, "--release-commit")
    package_tree = normalize_sha1(args.package_tree, "--package-tree")
    subdir = normalize_subdir(args.subdir)
    expected_repo = normalize_repo(args.repo, "--repo") if args.repo else None

    project = load_toml(args.project, "--project")
    name = project.get("name")
    uuid = project.get("uuid")
    version = project.get("version")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Project.toml is missing a valid string 'name'")
    if not isinstance(uuid, str) or not UUID_RE.fullmatch(uuid.strip().lower()):
        raise ValueError("Project.toml is missing a valid canonical 'uuid'")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("Project.toml is missing a valid string 'version'")
    name = name.strip()
    uuid = uuid.strip().lower()
    version = version.strip()

    tag = args.tag.strip() if args.tag else f"v{version}"
    if not tag:
        raise ValueError("--tag must be non-empty")

    refs = parse_ls_remote_tags(args.ls_remote_tags)
    release_doc = load_json(args.release_json, "--release-json")
    manifest = load_toml(args.manifest, "--manifest")
    registry_versions = load_toml(args.registry_versions, "--registry-versions") if args.registry_versions else None
    registry_package = load_toml(args.registry_package, "--registry-package") if args.registry_package else None
    installed_project = load_toml(args.installed_project, "--installed-project") if args.installed_project else None

    mismatches: list[dict[str, Any]] = []

    def fail(code: str, detail: str, expected: Any = None, observed: Any = None) -> None:
        item: dict[str, Any] = {"code": code, "detail": detail}
        if expected is not None:
            item["expected"] = expected
        if observed is not None:
            item["observed"] = observed
        mismatches.append(item)

    allowed_tags = {f"v{version}", f"{name}-v{version}"} if subdir else {f"v{version}"}
    if tag not in allowed_tags:
        fail("tag_version_mismatch", "tag does not match Project.toml version", sorted(allowed_tags), tag)

    direct_ref = f"refs/tags/{tag}"
    peeled_ref = f"refs/tags/{tag}^{{}}"
    tag_oid = refs.get(direct_ref)
    peeled_oid = refs.get(peeled_ref)
    tag_kind = "missing"
    dereferenced_commit: str | None = None
    if tag_oid is None:
        fail("missing_remote_tag", f"remote tag {direct_ref} not found in ls-remote output", direct_ref, None)
    elif peeled_oid is not None:
        tag_kind = "annotated"
        dereferenced_commit = peeled_oid
        if peeled_oid == tag_oid:
            fail("invalid_annotated_tag", "annotated tag object SHA unexpectedly equals peeled commit SHA", release_commit, peeled_oid)
        if peeled_oid != release_commit:
            fail("tag_commit_mismatch", "annotated tag dereferenced commit does not equal verified release commit", release_commit, peeled_oid)
    else:
        tag_kind = "lightweight"
        dereferenced_commit = tag_oid
        if args.mode == "url":
            fail("unannotated_tag", "URL-only releases require an annotated remote tag", "annotated", "lightweight")
        if tag_oid != release_commit:
            fail("tag_commit_mismatch", "lightweight tag commit does not equal verified release commit", release_commit, tag_oid)

    release_tag = release_doc.get("tagName", release_doc.get("tag_name"))
    is_draft = release_doc.get("isDraft", release_doc.get("draft"))
    is_prerelease = release_doc.get("isPrerelease", release_doc.get("prerelease"))
    target_commitish = release_doc.get("targetCommitish", release_doc.get("target_commitish"))
    if not isinstance(release_tag, str) or not isinstance(is_draft, bool) or not isinstance(is_prerelease, bool):
        raise ValueError("--release-json must contain tagName/tag_name (str), isDraft/draft (bool), and isPrerelease/prerelease (bool)")
    if release_tag != tag:
        fail("release_tag_mismatch", "GitHub release tagName does not equal expected tag", tag, release_tag)
    if is_draft:
        fail("draft_release", "GitHub release is still a draft", False, True)
    expected_prerelease = "-" in version
    if is_prerelease != expected_prerelease:
        fail("prerelease_mismatch", "GitHub release prerelease flag disagrees with version", expected_prerelease, is_prerelease)
    if isinstance(target_commitish, str) and SHA1_RE.fullmatch(target_commitish.strip().lower()):
        if target_commitish.strip().lower() != release_commit:
            fail(
                "release_target_commitish_sha_mismatch",
                "GitHub release targetCommitish SHA disagrees with verified release commit",
                release_commit,
                target_commitish.strip().lower(),
            )

    if registry_versions is not None:
        reg_entry = registry_versions.get(version)
        if not isinstance(reg_entry, dict):
            fail("registry_version_missing", f"General Versions.toml has no entry for {version}", version, None)
        else:
            if reg_entry.get("yanked") is True:
                fail("registry_version_yanked", f"General Versions.toml marks {version} as yanked", False, True)
            reg_tree = reg_entry.get("git-tree-sha1")
            if reg_tree != package_tree:
                fail("registry_tree_mismatch", "General Versions.toml git-tree-sha1 does not match verified package tree", package_tree, reg_tree)

    if registry_package is not None:
        if registry_package.get("name") != name:
            fail("registry_package_name_mismatch", "General Package.toml name mismatch", name, registry_package.get("name"))
        reg_uuid = registry_package.get("uuid")
        if not isinstance(reg_uuid, str) or reg_uuid.strip().lower() != uuid:
            fail("registry_package_uuid_mismatch", "General Package.toml uuid mismatch", uuid, reg_uuid)
        reg_repo_raw = registry_package.get("repo")
        if not isinstance(reg_repo_raw, str):
            fail("registry_package_repo_mismatch", "General Package.toml is missing repo URL", expected_repo, reg_repo_raw)
        else:
            try:
                reg_repo = normalize_repo(reg_repo_raw, "Package.toml repo")
            except ValueError:
                fail("registry_package_repo_mismatch", "General Package.toml repo URL is invalid", expected_repo, reg_repo_raw)
            else:
                if reg_repo != expected_repo:
                    fail("registry_package_repo_mismatch", "General Package.toml repo does not match --repo", expected_repo, reg_repo)
        reg_subdir_raw = registry_package.get("subdir")
        reg_subdir = normalize_subdir(reg_subdir_raw, "Package.toml subdir") if isinstance(reg_subdir_raw, str) else None
        if reg_subdir != subdir:
            fail("registry_package_subdir_mismatch", "General Package.toml subdir does not match --subdir", subdir, reg_subdir)

    matches = manifest_entries(manifest, name, uuid)
    if len(matches) == 0:
        fail("manifest_entry_missing", f"Manifest.toml has no entry for {name} ({uuid})", f"{name}:{uuid}", None)
    elif len(matches) > 1:
        fail("manifest_entry_ambiguous", f"Manifest.toml has multiple entries for {name} ({uuid})", 1, len(matches))
    else:
        entry = matches[0]
        if "path" in entry:
            fail("manifest_dev_path_override", "Manifest.toml uses a local path override instead of a release install", None, entry["path"])
        if entry.get("version") != version:
            fail("manifest_version_mismatch", "Manifest.toml resolved version does not match Project.toml", version, entry.get("version"))
        if entry.get("git-tree-sha1") != package_tree:
            fail("manifest_tree_mismatch", "Manifest.toml git-tree-sha1 does not match verified package tree", package_tree, entry.get("git-tree-sha1"))
        if args.mode == "general":
            unexpected = {k: entry[k] for k in ("repo-url", "repo-rev", "repo-subdir") if k in entry}
            if unexpected:
                fail(
                    "manifest_unexpected_url_source",
                    "General install manifest must not carry repo-url/repo-rev/repo-subdir fields",
                    {},
                    unexpected,
                )
        else:
            if entry.get("repo-rev") != tag:
                fail("manifest_repo_rev_mismatch", "URL install manifest repo-rev must equal the exact release tag", tag, entry.get("repo-rev"))
            repo_url_raw = entry.get("repo-url")
            if not isinstance(repo_url_raw, str):
                fail("manifest_repo_url_mismatch", "URL install manifest is missing repo-url", expected_repo, repo_url_raw)
            else:
                try:
                    obs_repo = normalize_repo(repo_url_raw, "Manifest.toml repo-url")
                except ValueError:
                    fail("manifest_repo_url_mismatch", "URL install manifest repo-url is invalid", expected_repo, repo_url_raw)
                else:
                    if obs_repo != expected_repo:
                        fail("manifest_repo_url_mismatch", "URL install manifest repo-url does not match --repo", expected_repo, obs_repo)
            obs_subdir_raw = entry.get("repo-subdir")
            obs_subdir = normalize_subdir(obs_subdir_raw, "Manifest.toml repo-subdir") if isinstance(obs_subdir_raw, str) else None
            if obs_subdir != subdir:
                fail("manifest_repo_subdir_mismatch", "URL install manifest repo-subdir does not match --subdir", subdir, obs_subdir)

    if installed_project is not None:
        inst_deps = installed_project.get("deps")
        obs_dep_uuid = inst_deps.get(name) if isinstance(inst_deps, dict) else None
        if not isinstance(obs_dep_uuid, str) or obs_dep_uuid.strip().lower() != uuid:
            fail("installed_project_dep_mismatch", "Fresh install Project.toml [deps] does not pin the package UUID", uuid, obs_dep_uuid)
        if args.mode == "general":
            inst_compat = installed_project.get("compat")
            if isinstance(inst_compat, dict) and name in inst_compat:
                fail(
                    "installed_project_compat_pin",
                    "General verification environment must not pin the package version in [compat]",
                    None,
                    inst_compat[name],
                )

    return {
        "ok": not mismatches,
        "mode": args.mode,
        "package": {"name": name, "uuid": uuid, "version": version},
        "tag": tag,
        "tag_kind": tag_kind,
        "release_commit": release_commit,
        "dereferenced_commit": dereferenced_commit,
        "package_tree": package_tree,
        "subdir": subdir,
        "repo": expected_repo,
        "target_commitish": target_commitish,
        "mismatches": mismatches,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_release.py",
        description="Verify pinned Julia release tag, package tree, registry entry, and installed manifest offline.",
    )
    parser.add_argument("--mode", choices=("general", "url"), required=True, help="distribution path to verify")
    parser.add_argument("--project", type=Path, required=True, help="Project.toml saved from the verified release commit")
    parser.add_argument("--release-commit", required=True, help="verified 40-char lowercase Git commit SHA")
    parser.add_argument("--package-tree", required=True, help="verified 40-char lowercase Git tree SHA-1 (root or subdir)")
    parser.add_argument("--ls-remote-tags", type=Path, required=True, help="saved `git ls-remote --tags origin` output")
    parser.add_argument("--release-json", type=Path, required=True, help="saved GitHub release JSON")
    parser.add_argument("--manifest", type=Path, required=True, help="fresh-depot installed Manifest.toml")
    parser.add_argument("--repo", help="GitHub OWNER/REPO or URL (required for url mode and --registry-package)")
    parser.add_argument("--subdir", help="monorepo package subdirectory relative to repository root")
    parser.add_argument("--tag", help="expected release tag (default: v<Project.toml.version>)")
    parser.add_argument("--registry-versions", type=Path, help="General registry Versions.toml (required for general mode)")
    parser.add_argument("--registry-package", type=Path, help="General registry Package.toml (optional for general mode)")
    parser.add_argument("--installed-project", type=Path, help="fresh-depot verification Project.toml (optional)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = verify(args)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
