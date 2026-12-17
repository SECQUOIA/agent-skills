#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf4llm==1.28.2", "pyyaml==6.0.2"]
# ///
"""Create, ingest, validate, and index a literature knowledge base."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import email.utils
import errno
import fcntl
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

import yaml


class QuotedString(str):
    pass


class FrontmatterDumper(yaml.SafeDumper):
    pass


FrontmatterDumper.add_representer(
    QuotedString,
    lambda dumper, value: dumper.represent_scalar("tag:yaml.org,2002:str", value, style='"'),
)


TYPES = {
    "article", "preprint", "chapter", "book", "thesis", "proceedings",
    "report", "dataset", "software", "standard", "other",
}
ACCESSES = {"open", "user-supplied", "none"}
FULLTEXTS = {"pymupdf4llm", "pdftotext", "text", "none"}
STATUSES = {"unread", "read"}
REQUIRED_PRESENT = {
    "slug", "title", "authors", "year", "venue", "type", "access",
    "fulltext", "status", "added", "candidate_id", "relevance",
}
REQUIRED_NONEMPTY = {
    "slug", "title", "type", "access", "fulltext", "status", "added",
    "candidate_id", "relevance",
}
PAGE_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
REF_RE = re.compile(r"\[\[([^]\n]+)\]\]")
LOCATOR_PREFIX = re.compile(r"\s*pp?\.", re.I)
# A complete locator may end at Markdown punctuation or a prose em dash.
LOCATOR = re.compile(
    r"\s+p\.([0-9]{1,9})(?:([-–—])([0-9]{1,9}))?"
    r"(?!\s*[-–—]\s*\d)(?=$|\s|[.,;:!?)}\]*\"'~\x60_](?!\d)|—[^\W\d_])"
)
GET_INTERVALS = {
    "api.semanticscholar.org": 1.1,
    "api.openalex.org": 0.15,
    "api.crossref.org": 0.15,
    "export.arxiv.org": 3.0,
    "www.ebi.ac.uk": 0.15,
}
KB_LOCK_BUSY_EXIT = 75
DEFAULT_KB_LOCK_TIMEOUT = 30.0


class KBLockTimeoutError(TimeoutError):
    pass


class KBLockError(OSError):
    pass


def kb_lock_timeout(override: float | None = None) -> float:
    raw = os.environ.get("LIT_KB_LOCK_TIMEOUT", "").strip() if override is None else str(override)
    if not raw:
        return DEFAULT_KB_LOCK_TIMEOUT
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"invalid lock timeout: {raw!r}") from exc
    if value < 0 or value != value or value == float("inf"):
        raise ValueError(f"lock timeout must be a finite non-negative number: {raw!r}")
    return value


@contextmanager
def kb_lock(kb: Path, *, shared: bool = False, timeout: float | None = None) -> Iterator[None]:
    kb_root = kb.absolute()
    if os.path.islink(kb_root):
        raise KBLockError(f"{kb_root}: knowledge-base root is a symlink")
    if not kb_root.is_dir():
        raise KBLockError(f"{kb_root}: knowledge-base directory is missing")
    wait_seconds = kb_lock_timeout(timeout)
    lock_path = kb_root / ".lock"
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise KBLockError(f"{lock_path}: cannot open lock file safely ({exc})") from exc
    locked = False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise KBLockError(f"{lock_path}: lock path must be a regular file")
        mode = (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(fd, mode)
                locked = True
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise KBLockTimeoutError(f"KB_BUSY={kb_root}")
                time.sleep(min(0.05, max(0.005, remaining)))
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN}:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise KBLockTimeoutError(f"KB_BUSY={kb_root}")
                    time.sleep(min(0.05, max(0.005, remaining)))
                else:
                    raise KBLockError(f"{lock_path}: filesystem locking failed ({exc})") from exc
        yield
    finally:
        if locked:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def atomic_write_text(target: Path, content: str) -> None:
    if target.is_symlink():
        raise OSError(f"{target}: refusing to overwrite symlink")
    mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o644
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return " and ".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def normalize_doi(value: Any) -> str:
    raw = text(value).lower()
    raw = re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", raw)
    normalized = raw.rstrip(" \t\r\n.,;:'\"")
    for opening, closing in (("(", ")"), ("[", "]"), ("{", "}")):
        while normalized.endswith(closing) and normalized.count(closing) > normalized.count(opening):
            normalized = normalized[:-1].rstrip(" \t\r\n.,;:'\"")
    return normalized


def normalize_arxiv(value: Any) -> str:
    raw = re.sub(r"^arxiv:\s*", "", text(value).lower())
    return re.sub(r"v\d+$", "", raw.strip().rstrip(".,;:'\""))


def ascii_words(value: Any) -> list[str]:
    folded = unicodedata.normalize("NFKD", text(value)).encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9]+", folded.lower())


def normalize_title(value: Any) -> str:
    return "".join(ascii_words(value))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{path}:{number}: malformed JSON: {exc.msg}")
            continue
        if not isinstance(record, dict):
            errors.append(f"{path}:{number}: candidate must be a JSON object")
            continue
        records.append(record)
    if errors:
        raise ValueError("\n".join(errors))
    return records


def frontmatter(path: Path) -> dict[str, Any]:
    content = path.read_text(encoding="utf-8")
    match = re.match(r"\A---\s*\n(.*?)\n---(?:\s*\n|\s*\Z)", content, re.DOTALL)
    if not match:
        raise ValueError("missing YAML frontmatter")
    data = yaml.safe_load(match.group(1))
    if not isinstance(data, dict):
        raise ValueError("frontmatter is not a mapping")
    return data


def note_body(content: str) -> str:
    match = re.match(r"\A---\s*\n.*?\n---(?:\s*\n|\s*\Z)", content, re.DOTALL)
    return content[match.end():] if match else content


def kb_papers(kb: Path) -> dict[str, dict[str, Any]]:
    papers: dict[str, dict[str, Any]] = {}
    root = kb / "papers"
    if not root.is_dir():
        return papers
    for note in sorted(root.glob("*/paper.md")):
        if note.parent.is_symlink() or note.is_symlink():
            continue
        try:
            papers[note.parent.name] = frontmatter(note)
        except (OSError, UnicodeError, yaml.YAMLError, ValueError):
            continue
    return papers


def identity_maps(papers: dict[str, dict[str, Any]]) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    dois: dict[str, str] = {}
    arxivs: dict[str, str] = {}
    titles: dict[str, str] = {}
    for slug, data in papers.items():
        doi = normalize_doi(data.get("doi"))
        arxiv = normalize_arxiv(data.get("arxiv"))
        title_key = normalize_title(data.get("title"))
        if doi:
            dois.setdefault(doi, slug)
        if arxiv:
            arxivs.setdefault(arxiv, slug)
        if title_key:
            titles.setdefault(title_key, slug)
    return dois, arxivs, titles


def kb_structure_errors(kb: Path) -> list[str]:
    if os.path.islink(kb):
        return [f"{kb}: knowledge-base root is a symlink"]
    if not kb.is_dir():
        return [f"{kb}: knowledge-base directory is missing"]
    papers = kb / "papers"
    if os.path.islink(papers):
        return [f"{papers}: papers directory is a symlink"]
    if not papers.is_dir():
        return [f"{papers}: papers directory is missing"]
    staging = kb / ".staging"
    if os.path.islink(staging):
        return [f"{staging}: staging directory is a symlink"]
    try:
        ensure_git_ignored(kb)
    except (ValueError, OSError) as exc:
        return [f"cannot verify knowledge-base privacy: {exc}"]
    return []


def command_init(args: argparse.Namespace) -> int:
    project = args.project.absolute()
    kb = project / "literature"
    if not project.is_dir():
        print(f"ERROR: project directory does not exist: {project}", file=sys.stderr)
        return 1
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0)
    dir_fd = os.open(project, dir_flags)
    locked = False
    try:
        try:
            wait_seconds = kb_lock_timeout(getattr(args, "lock_timeout", None))
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(dir_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    print(f"KB_BUSY={kb}", file=sys.stderr)
                    return KB_LOCK_BUSY_EXIT
                time.sleep(min(0.05, max(0.005, remaining)))
            except OSError as exc:
                if exc.errno in {errno.EACCES, errno.EAGAIN}:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        print(f"KB_BUSY={kb}", file=sys.stderr)
                        return KB_LOCK_BUSY_EXIT
                    time.sleep(min(0.05, max(0.005, remaining)))
                else:
                    print(f"ERROR: {project}: filesystem locking failed ({exc})", file=sys.stderr)
                    return 1
        if kb.is_symlink():
            print(f"ERROR: knowledge-base path is a symlink: {kb}", file=sys.stderr)
            return 1
        if kb.exists():
            print(f"ERROR: knowledge base already exists: {kb}", file=sys.stderr)
            return 1
        template = Path(__file__).resolve().parent.parent / "assets" / "kb-template"
        stage = unique_staging_path(project, ".literature-init")
        try:
            shutil.copytree(template, stage, symlinks=True)
            generate_derived(stage, {})
            ensure_git_ignored(kb, initialize=True)
            os.rename(stage, kb)
        except ValueError as exc:
            shutil.rmtree(stage, ignore_errors=True)
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        except OSError as exc:
            shutil.rmtree(stage, ignore_errors=True)
            if exc.errno in {errno.EEXIST, errno.ENOTEMPTY, errno.EISDIR, errno.ENOTDIR} or kb.exists() or kb.is_symlink():
                print(f"ERROR: knowledge base already exists: {kb}", file=sys.stderr)
                return 1
            print(f"ERROR: could not initialize knowledge base: {exc}", file=sys.stderr)
            return 1
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
    finally:
        if locked:
            try:
                fcntl.flock(dir_fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(dir_fd)
    print(f"INITIALIZED={kb}")
    return 0


def ensure_git_ignored(kb: Path, *, initialize: bool = False) -> None:
    """Only init may add a rule. Recheck before using an existing Git-backed KB."""
    kb = kb.resolve()
    if (kb / ".git").exists():
        raise ValueError("knowledge base must not be a Git worktree")
    # Keep Git discovery and user configuration, excluding credentials and any
    # parent hook's index, worktree or command-specific configuration.
    settings = (
        "PATH", "HOME", "XDG_CONFIG_HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM",
        "GIT_CONFIG_NOSYSTEM", "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    )
    env = {key: os.environ[key] for key in settings if key in os.environ}
    env["LC_ALL"] = "C"

    def git(directory: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(["git", "-C", str(directory), *args], env=env, capture_output=True)

    enclosing_git = any((parent / ".git").exists() for parent in kb.parents)
    try:
        repo = git(kb.parent, "rev-parse", "--show-toplevel")
    except FileNotFoundError:
        if enclosing_git:
            raise ValueError(f"Git is required to verify ignore rules for {kb}") from None
        return
    if repo.returncode:
        if b"not a git repository" in repo.stderr and not enclosing_git:
            return
        raise ValueError(f"cannot identify enclosing worktree for {kb}")
    root = Path(os.fsdecode(repo.stdout.removesuffix(b"\n"))).resolve()
    relative = kb.relative_to(root).as_posix()
    if "\n" in relative or "\r" in relative:
        raise ValueError("knowledge-base path contains a line break")
    tracked = git(root, "--literal-pathspecs", "ls-files", "-z", "--", relative)
    if tracked.returncode or tracked.stdout:
        raise ValueError(f"{relative} contains tracked files or Git could not verify the index")

    def protected() -> bool:
        for suffix in ("/", "/inbox/example-paper.pdf"):
            result = git(root, "check-ignore", "--quiet", "--", relative + suffix)
            if result.returncode == 1:
                return False
            if result.returncode:
                raise ValueError(f"git check-ignore failed for {relative}")
        return True

    if protected():
        return
    if initialize:
        entry = ("/" if "/" in relative else "") + re.sub(r"([\\*?\[\]])", r"\\\1", relative) + "/"
        ignore_file = root / ".gitignore"
        if ignore_file.is_symlink():
            raise ValueError(f"will not update symlink {ignore_file}")
        with ignore_file.open("a+b") as handle:
            if handle.tell():
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    handle.write(b"\n")
            handle.write(os.fsencode(entry) + b"\n")
        if protected():
            print(f"ADDED_GITIGNORE={entry}")
            return
    raise ValueError(f"Git can see {relative}. Verify the enclosing ignore rules before proceeding.")


def merge_group(records: list[dict[str, Any]], indexes: list[int]) -> dict[str, Any]:
    merged = dict(records[indexes[0]])
    lanes: list[str] = []
    urls: list[str] = []
    oa_urls: list[str] = []
    for index in indexes:
        record = records[index]
        for key, value in record.items():
            if key not in merged or merged[key] in (None, "", []):
                merged[key] = value
        lane_values = record.get("lanes", record.get("lane", []))
        if not isinstance(lane_values, list):
            lane_values = [lane_values]
        for lane in lane_values:
            if text(lane) and text(lane) not in lanes:
                lanes.append(text(lane))
        for key, target in (("url", urls), ("oa_url", oa_urls)):
            values = record.get(f"{key}s", record.get(key, []))
            if not isinstance(values, list):
                values = [values]
            for url in values:
                if text(url) and text(url) not in target:
                    target.append(text(url))
        if len(text(record.get("relevance"))) > len(text(merged.get("relevance"))):
            merged["relevance"] = text(record.get("relevance"))
    if lanes:
        merged["lane"] = lanes[0]
        merged["lanes"] = lanes
    if urls:
        merged["url"] = urls[0]
        merged["urls"] = urls
    if oa_urls:
        merged["oa_url"] = oa_urls[0]
        merged["oa_urls"] = oa_urls
    doi = normalize_doi(merged.get("doi"))
    arxiv = normalize_arxiv(merged.get("arxiv"))
    if doi:
        merged["doi"] = doi
    if arxiv:
        merged["arxiv"] = arxiv
    return merged


def compact_candidate_line(candidate: dict[str, Any]) -> str:
    author = text(candidate.get("authors"))
    first_author = re.split(r"\s+and\s+|,", author, maxsplit=1, flags=re.I)[0] or "-"
    title_value = text(candidate.get("title"))
    short_title = title_value if len(title_value) <= 52 else title_value[:49] + "..."
    access = "file" if candidate.get("file") else ("open" if candidate.get("oa_url") else "none")
    return f"{candidate['id']:<12} {text(candidate.get('in_kb')) or '-':<24} {text(candidate.get('year')) or '-':<6} {first_author[:18]:<18} {short_title:<52} {access}"


def command_dedup(args: argparse.Namespace) -> int:
    structure_errors = kb_structure_errors(args.kb)
    if structure_errors:
        for error in structure_errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    records: list[dict[str, Any]] = []
    try:
        for lane in args.lanes:
            records.extend(read_jsonl(lane))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1

    parent = list(range(len(records)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root if left_root < right_root else right_root
            parent[left_root] = min(left_root, right_root)

    seen_doi: dict[str, int] = {}
    seen_arxiv: dict[str, int] = {}
    for index, record in enumerate(records):
        for normalized, seen in (
            (normalize_doi(record.get("doi")), seen_doi),
            (normalize_arxiv(record.get("arxiv")), seen_arxiv),
        ):
            if normalized:
                if normalized in seen:
                    union(index, seen[normalized])
                else:
                    seen[normalized] = index

    groups: dict[int, list[int]] = defaultdict(list)
    for index in range(len(records)):
        groups[find(index)].append(index)
    candidates = []
    for indexes in groups.values():
        conflicts = {}
        for key, normalize in (("doi", normalize_doi), ("arxiv", normalize_arxiv)):
            values = {normalize(records[i].get(key)) for i in indexes} - {""}
            if len(values) > 1:
                conflicts[key] = sorted(values)
        if conflicts:
            # Retain the entire connected component, including ambiguous bridge rows.
            print(f"WARNING: conflicting identifiers {conflicts}", file=sys.stderr)
            candidates.extend(dict(records[i], identifier_conflict=conflicts) for i in indexes)
        else:
            candidates.append(merge_group(records, indexes))

    try:
        with kb_lock(args.kb, shared=True, timeout=getattr(args, "lock_timeout", None)):
            papers = kb_papers(args.kb)
    except KBLockTimeoutError as exc:
        print(str(exc), file=sys.stderr)
        return KB_LOCK_BUSY_EXIT
    except (KBLockError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    kb_dois, kb_arxivs, kb_titles = identity_maps(papers)
    for number, candidate in enumerate(candidates, 1):
        candidate["id"] = f"{args.prefix}-N{number:03d}"
        doi = normalize_doi(candidate.get("doi"))
        arxiv = normalize_arxiv(candidate.get("arxiv"))
        title_key = normalize_title(candidate.get("title"))
        owner = (kb_dois.get(doi) if doi else None) or (kb_arxivs.get(arxiv) if arxiv else None) or (kb_titles.get(title_key) if title_key else None)
        if owner:
            candidate["in_kb"] = owner

    title_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for candidate in candidates:
        title_key = normalize_title(candidate.get("title"))
        if title_key:
            title_groups[title_key].append(candidate)
    for matches in title_groups.values():
        if len(matches) > 1:
            for candidate in matches:
                candidate["possible_duplicate_of"] = [other["id"] for other in matches if other is not candidate]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        for candidate in candidates:
            handle.write(json.dumps(candidate, ensure_ascii=False) + "\n")
    print(f"{'ID':<12} {'IN_KB':<24} {'YEAR':<6} {'FIRST AUTHOR':<18} {'TITLE':<52} ACCESS")
    for candidate in candidates:
        print(compact_candidate_line(candidate))
    print(f"INPUT={len(records)} CANDIDATES={len(candidates)} COLLAPSED={len(records) - len(candidates)} IN_KB={sum('in_kb' in item for item in candidates)}")
    return 0


def source_extension(data: bytes, content_type: str = "", url: str = "") -> str:
    lowered = data[:512]
    if lowered.startswith(b"\xef\xbb\xbf"):
        lowered = lowered[3:]
    lowered = lowered.lstrip()
    if lowered.lower().startswith(b"<?xml"):
        end = lowered.find(b"?>")
        if end >= 0:
            lowered = lowered[end + 2:].lstrip()
    lowered = lowered.lower()
    ctype = content_type.lower()
    suffix = Path(urlparse(url).path).suffix.lower()
    if data.startswith(b"%PDF-"):
        return "pdf"
    if lowered.startswith((b"<!doctype html", b"<html")) or "html" in ctype:
        return "html"
    media_type = ctype.split(";", 1)[0].strip()
    if media_type in {"application/xml", "text/xml"} or media_type.endswith("+xml") or suffix == ".xml":
        return "xml"
    if "spreadsheetml" in ctype or suffix == ".xlsx":
        return "xlsx"
    if data.startswith(b"PK\x03\x04") or "zip" in ctype:
        return "zip"
    if "json" in ctype:
        return "json"
    if "markdown" in ctype or suffix in {".md", ".markdown"}:
        return "md"
    if ctype.startswith("text/") or suffix == ".txt":
        return "txt"
    if lowered.startswith((b"{", b"[")):
        return "json"
    return "bin"


def read_prefix(path: Path, limit: int = 512) -> bytes:
    with path.open("rb") as handle:
        return handle.read(limit)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_pages(path: Path, pages: Iterable[str]) -> None:
    page_list = list(pages)
    if not page_list or not any(page.strip() for page in page_list):
        raise ValueError("extractor returned no usable text")
    chunks = []
    for number, page in enumerate(page_list, 1):
        safe_page = PAGE_RE.sub(lambda match: match.group(0).replace("<!--", "<!- -", 1), page)
        chunks.append(f"<!-- page {number} -->\n\n{safe_page.strip()}\n")
    path.write_text("\n".join(chunks), encoding="utf-8")


class FulltextHTMLParser(HTMLParser):
    """Linearize explicitly selected full text, without executing page content."""

    blocks = {"p", "div", "section", "article", "li", "tr", "pre", "blockquote"}
    skipped = {"script", "style", "noscript", "svg", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.skipped:
            self.skip_stack.append(tag)
        if self.skip_stack:
            return
        if re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in self.blocks or tag == "br":
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if self.skip_stack:
            if tag == self.skip_stack[-1]:
                self.skip_stack.pop()
            return
        if tag in self.blocks or re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_stack:
            self.parts.append(data)


class FulltextJATSParser(HTMLParser):
    blocks = {
        "title", "article-title", "p", "sec", "abstract", "ref", "tr", "list-item",
        "disp-formula", "caption", "contrib", "aff", "article-id", "journal-id",
        "journal-title", "abbrev-journal-title", "issn", "publisher-name", "pub-date",
        "volume", "issue", "fpage", "lpage", "page-range", "permissions", "license",
    }
    spaced = {"surname", "given-names", "year", "month", "day", "institution", "kwd"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root_tag: str | None = None
        self.body_depth = 0
        self.body_parts: list[str] = []
        self.parts: list[str] = []

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.rsplit(":", 1)[-1].lower()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        local = self._local_name(tag)
        if self.root_tag is None:
            self.root_tag = local
        if local == "body":
            self.body_depth += 1
        if local in self.blocks:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        local = self._local_name(tag)
        if local == "body" and self.body_depth > 0:
            self.body_depth -= 1
        if local in {"td", "th"}:
            self.parts.append(" | ")
        elif local in self.spaced:
            self.parts.append(" ")
        if local in self.blocks:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)
        if self.body_depth > 0:
            self.body_parts.append(data)


def extract_fulltext_document(source: Path, output: Path, format_name: str) -> None:
    """Opt-in HTML/JATS extraction; the caller must verify it is full text."""
    content = source.read_text(encoding="utf-8-sig")
    if format_name == "html":
        parser = FulltextHTMLParser()
        parser.feed(content)
        parser.close()
        extracted = "".join(parser.parts)
    elif format_name == "text":
        if len(content.strip()) < 200:
            raise ValueError("full-text document contains fewer than 200 text characters")
        write_pages(output, [content])
        return
    elif format_name == "jats":
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", content, re.IGNORECASE):
            raise ValueError("JATS source must not contain DTD or ENTITY declarations")
        jats_parser = FulltextJATSParser()
        jats_parser.feed(content)
        jats_parser.close()
        if jats_parser.root_tag != "article" or not "".join(jats_parser.body_parts).strip():
            raise ValueError("JATS source must contain an article with a nonempty body")
        extracted = "".join(jats_parser.parts)
    else:
        raise ValueError("fulltext_format must be html, jats, or text")
    extracted = "\n".join(re.sub(r"[\t \f\v]+", " ", line).strip() for line in extracted.splitlines())
    extracted = re.sub(r"\n{3,}", "\n\n", extracted).strip()
    if len(extracted) < 200:
        raise ValueError("full-text document contains fewer than 200 text characters")
    write_pages(output, [extracted])


def pymupdf_worker(source: Path, output: Path, *, use_ocr: bool = False) -> int:
    try:
        import pymupdf4llm
    except ImportError as exc:
        raise RuntimeError(
            "pymupdf4llm unavailable: execute lit.py directly so its uv shebang provisions dependencies"
        ) from exc
    delay = os.environ.get("LIT_TEST_PYMUPDF_DELAY")
    if delay:
        time.sleep(float(delay))
    ocr_options = {}
    if use_ocr:
        from pymupdf4llm.ocr import tesseract_api
        ocr_options = {"ocr_function": tesseract_api.exec_ocr, "force_ocr": True}
    chunks = pymupdf4llm.to_markdown(str(source), page_chunks=True,
                                    use_ocr=use_ocr, **ocr_options)
    if not isinstance(chunks, list) or not chunks:
        raise ValueError("pymupdf4llm returned no page chunks")
    pages = []
    for chunk in chunks:
        if not isinstance(chunk, dict) or not isinstance(chunk.get("text"), str):
            raise ValueError("invalid pymupdf4llm page chunk")
        pages.append(chunk["text"])
    write_pages(output, pages)
    return 0


def extraction_failure(exc: BaseException, timeout: float) -> str:
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"timeout after {timeout:g}s"
    if isinstance(exc, subprocess.CalledProcessError):
        stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else text(exc.stderr)
        tail = stderr.strip().splitlines()[-1] if stderr.strip() else f"exit {exc.returncode}"
        return f"{type(exc).__name__}: {tail}"
    return f"{type(exc).__name__}: {exc}"


def pymupdf_timeout_seconds(override: float | None = None) -> float:
    raw = override if override is not None else float(os.environ.get("LIT_PYMUPDF_TIMEOUT", "300"))
    return max(0.001, min(3600.0, float(raw)))


def extract_pdf(source: Path, output: Path, timeout: float | None = None,
                *, use_ocr: bool = False) -> tuple[str, str]:
    timeout_seconds = pymupdf_timeout_seconds(timeout)
    try:
        command = [sys.executable, str(Path(__file__).resolve()), "_extract-pymupdf", str(source), str(output)]
        if use_ocr:
            command.append("--ocr")
        subprocess.run(
            command,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
        return "pymupdf4llm", (
            "Explicit local Tesseract OCR; verify recognized text, formulas, and tables against the original PDF."
            if use_ocr else ""
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        primary_failure = extraction_failure(exc, timeout_seconds)
        output.unlink(missing_ok=True)
    executable = shutil.which("pdftotext")
    if not executable:
        return "none", f"pymupdf4llm failed: {primary_failure}; pdftotext not found"
    try:
        result = subprocess.run(
            [executable, str(source), "-"], check=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        pages = result.stdout.decode("utf-8", errors="replace").split("\f")
        if pages and not pages[-1].strip():
            pages.pop()
        write_pages(output, pages)
        return "pdftotext", f"pymupdf4llm failed: {primary_failure}; used pdftotext"
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        output.unlink(missing_ok=True)
        fallback_failure = extraction_failure(exc, 120)
        return "none", f"pymupdf4llm failed: {primary_failure}; pdftotext failed: {fallback_failure}"


def surname_for(authors: Any, title_value: Any) -> str:
    author_text = text(authors)
    if author_text:
        first = re.split(r"\s+and\s+", author_text, maxsplit=1, flags=re.I)[0].strip()
        if " and " in author_text.lower() and "," in first:
            words = ascii_words(first.split(",", 1)[0])
        else:
            first = first.split(",", 1)[0]
            words = ascii_words(first)
        if words and words[-1] != "unknown":
            return words[-1]
    title_words = [word for word in ascii_words(title_value) if word != "unknown"]
    return title_words[0] if title_words else "paper"


def make_slug(candidate: dict[str, Any], occupied: set[str]) -> str:
    surname = surname_for(candidate.get("authors"), candidate.get("title"))
    year_match = re.search(r"\d{4}", text(candidate.get("year")))
    year = year_match.group(0) if year_match else "0000"
    title_words = [word for word in ascii_words(candidate.get("title")) if word != "unknown"][:5] or ["paper"]
    base = "-".join([f"{surname}{year}", *title_words])
    base = "-".join(re.findall(r"[a-z0-9]+", base)) or "paper0000-paper"
    slug = base
    suffix = 2
    while slug in occupied:
        slug = f"{base}-{suffix}"
        suffix += 1
    occupied.add(slug)
    return slug


def mapped_type(value: Any) -> str:
    raw = text(value).lower()
    if raw in TYPES:
        return raw
    mappings = (
        ("preprint", "preprint"), ("arxiv", "preprint"),
        ("conference", "proceedings"), ("proceeding", "proceedings"),
        ("journal", "article"), ("article", "article"),
        ("chapter", "chapter"), ("book", "book"), ("thesis", "thesis"),
        ("dissertation", "thesis"), ("report", "report"),
        ("dataset", "dataset"), ("software", "software"),
        ("standard", "standard"),
    )
    return next((result for token, result in mappings if token in raw), "other")


def yaml_document(data: dict[str, Any]) -> str:
    quoted = {
        key: QuotedString(value) if isinstance(value, str) else value
        for key, value in data.items()
    }
    return yaml.dump(
        quoted, Dumper=FrontmatterDumper, allow_unicode=True,
        sort_keys=False, width=10**6,
    ).strip()


def paper_note(data: dict[str, Any]) -> str:
    slug = data["slug"]
    locator_example = chr(96) + f"[[{slug}]] p.N" + chr(96)
    return (
        f"---\n{yaml_document(data)}\n---\n\n"
        "<!-- unread -->\n\n"
        "This package is unread. A reader must replace this body with source-grounded notes "
        f"and cite claims with {locator_example} locators.\n\n"
        "## Summary\n\nUnread.\n\n"
        "## Findings and locators\n\nUnread.\n"
    )


CONTACT_EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$")
LOOPBACK_TEST_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def valid_contact_email(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 254 or any(ch in cleaned for ch in "\r\n"):
        return ""
    return cleaned if CONTACT_EMAIL_RE.fullmatch(cleaned) else ""


def resolve_contact_email() -> str:
    env_email = valid_contact_email(os.environ.get("LIT_CONTACT_EMAIL", ""))
    if env_email:
        return env_email
    email_file = Path(
        os.environ.get("LIT_CONTACT_EMAIL_FILE")
        or (Path.home() / ".config" / "lit" / "contact-email")
    )
    try:
        if email_file.is_file() and not email_file.is_symlink():
            lines = email_file.read_text(encoding="utf-8").splitlines()
            if lines:
                return valid_contact_email(lines[0])
    except (OSError, UnicodeDecodeError, ValueError):
        return ""
    return ""


def build_api_user_agent() -> str:
    email = resolve_contact_email()
    if email:
        return f"SECQUOIA literature tool (mailto:{email})"
    return "SECQUOIA literature tool"


def _is_nonpublic_ip(raw_ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw_ip.split("%", 1)[0])
    except ValueError:
        return False
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _is_disallowed_fetch_host(hostname: str) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return True
    if os.environ.get("LIT_ALLOW_LOOPBACK_FETCH") == "1" and host in LOOPBACK_TEST_HOSTS:
        return False
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return True
    if _is_nonpublic_ip(host):
        return True
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return any(_is_nonpublic_ip(info[4][0]) for info in infos)


def fetch(url: str, destination: Path, *, allow_html: bool = False) -> tuple[bool, dict[str, str]]:
    try:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname or ""
    except ValueError:
        return False, {"note": "invalid URL", "source_url": url, "http_status": ""}
    if scheme not in {"http", "https"}:
        return False, {"note": "unsupported URL scheme", "source_url": url, "http_status": ""}
    if _is_disallowed_fetch_host(hostname):
        return False, {"note": f"rejected non-public host ({hostname or 'missing'})", "source_url": url, "http_status": ""}
    marker = "__LIT_CURL_METADATA__"
    command = [
        "curl", "-q", "--proto", "=http,https", "--proto-redir", "=http,https",
        "--location", "--max-redirs", "5", "--connect-timeout", "20",
        "--max-time", "180", "--fail", "--user-agent",
        "Mozilla/5.0 (compatible; SECQUOIA literature tool)", "--output", str(destination),
        "--write-out", f"\\n{marker}%{{url_effective}}\\t%{{http_code}}\\t%{{content_type}}\\t%{{size_download}}",
        url,
    ]
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        return False, {"note": f"curl failed: {exc}", "source_url": url, "http_status": ""}
    metadata = {"source_url": url, "http_status": "", "content_type": "", "bytes": "0"}
    if marker in result.stdout:
        values = result.stdout.rsplit(marker, 1)[1].strip().split("\t")
        if len(values) == 4:
            metadata.update(dict(zip(("source_url", "http_status", "content_type", "bytes"), values)))
    if result.returncode:
        detail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else f"exit {result.returncode}"
        metadata["note"] = f"curl failed (HTTP {metadata['http_status'] or 'unknown'}): {detail}"
        return False, metadata
    try:
        size = destination.stat().st_size
        prefix = read_prefix(destination)
    except OSError as exc:
        metadata["note"] = f"download read failed: {exc}"
        return False, metadata
    if size < 1024:
        metadata["note"] = f"rejected body smaller than 1 KiB ({size} bytes)"
        return False, metadata
    content_type = metadata["content_type"]
    try:
        extension = source_extension(prefix, content_type, metadata["source_url"])
    except ValueError:
        metadata["note"] = "invalid URL"
        return False, metadata
    if extension == "html" and not allow_html:
        metadata["note"] = "rejected HTML body"
        return False, metadata
    try:
        claims_pdf = "pdf" in content_type.lower() or any(
            urlparse(item).path.lower().endswith(".pdf")
            for item in (url, metadata["source_url"])
        )
    except ValueError:
        metadata["note"] = "invalid URL"
        return False, metadata
    if claims_pdf and not prefix.startswith(b"%PDF-"):
        metadata["note"] = "rejected non-PDF body where PDF was expected"
        return False, metadata
    if not prefix.startswith(b"%PDF-"):
        metadata["note"] = f"non-PDF body ({content_type or 'unknown'}); no text extracted"
    return True, metadata


def package_metadata(candidate: dict[str, Any], decision_reason: str, slug: str, access: str,
                     fulltext_value: str, source: dict[str, str]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "slug": slug,
        "title": text(candidate.get("title")) or "Untitled paper",
        "authors": text(candidate.get("authors")),
        "year": text(candidate.get("year")),
        "venue": text(candidate.get("venue")),
        "type": mapped_type(candidate.get("type")),
        "access": access,
        "fulltext": fulltext_value,
        "status": "unread",
        "added": datetime.now(timezone.utc).date().isoformat(),
        "candidate_id": text(candidate.get("id")),
        "relevance": decision_reason,
    }
    for key in ("doi", "arxiv", "url", "relation"):
        value = text(candidate.get(key))
        if key == "doi":
            value = normalize_doi(value)
        elif key == "arxiv":
            value = normalize_arxiv(value)
        if value:
            data[key] = value
    for key in ("source_url", "retrieved", "source_sha256", "retrieval_note", "extraction_note"):
        if source.get(key):
            data[key] = source[key]
    return data


def unique_staging_path(root: Path, name: str) -> Path:
    path = root / f"{name}-{os.getpid()}"
    counter = 2
    while path.exists() or path.is_symlink():
        path = root / f"{name}-{os.getpid()}-{counter}"
        counter += 1
    return path


def remove_empty_staging(root: Path) -> None:
    try:
        root.rmdir()
    except OSError:
        pass


def build_package(kb: Path, candidate: dict[str, Any], reason: str, slug: str,
                  source_hashes: dict[str, str], promotion: bool = False) -> dict[str, Any]:
    staging_root = kb / ".staging"
    stage: Path | None = None
    source_info: dict[str, str] = {}
    access = "none"
    fulltext_value = "none"
    document_format = text(candidate.get("fulltext_format"))
    if document_format not in {"", "html", "jats", "text"}:
        raise ValueError("fulltext_format must be html, jats, or text")
    use_ocr = candidate.get("ocr", False)
    if not isinstance(use_ocr, bool):
        raise ValueError("ocr must be a boolean")
    try:
        if os.path.islink(staging_root):
            raise ValueError("staging directory is a symlink")
        staging_root.mkdir(exist_ok=True)
        stage = unique_staging_path(staging_root, slug)
        stage.mkdir(parents=True)
        temp_source = stage / "download"
        file_value = text(candidate.get("file"))
        if file_value:
            supplied = Path(file_value)
            if not supplied.is_absolute() or not supplied.is_file() or supplied.is_symlink():
                raise ValueError("user-supplied file must be an absolute regular-file path")
            shutil.copyfile(supplied, temp_source)
            if temp_source.stat().st_size == 0:
                raise ValueError("user-supplied file is empty")
            access = "user-supplied"
        elif text(candidate.get("oa_url")):
            retrieved = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            ok, fetched = fetch(text(candidate.get("oa_url")), temp_source,
                                allow_html=document_format == "html")
            source_info.update(fetched)
            source_info["retrieved"] = retrieved
            if ok:
                access = "open"
                if fetched.get("note"):
                    source_info["retrieval_note"] = fetched["note"]
            else:
                source_info["retrieval_note"] = fetched.get("note", "retrieval failed")
                temp_source.unlink(missing_ok=True)
                if promotion:
                    raise ValueError(source_info["retrieval_note"])
        else:
            source_info["retrieval_note"] = "no open url"

        if access != "none":
            prefix = read_prefix(temp_source)
            extension = source_extension(
                prefix, source_info.get("content_type", ""),
                source_info.get("source_url", file_value),
            )
            supplied_suffix = Path(file_value).suffix.lower()
            if (file_value and supplied_suffix in {".txt", ".md", ".markdown"}
                    and extension in {"txt", "md", "bin"}):
                extension = "txt" if supplied_suffix == ".txt" else "md"
            source_suffix = supplied_suffix if file_value else Path(
                urlparse(source_info.get("source_url", "")).path
            ).suffix.lower()
            original = stage / f"original.{extension}"
            temp_source.rename(original)
            source_info["source_sha256"] = sha256(original)
            duplicate = source_hashes.get(source_info["source_sha256"])
            if duplicate and duplicate != slug:
                shutil.rmtree(stage)
                remove_empty_staging(staging_root)
                return {
                    "access": access, "fulltext": "none",
                    "source_url": source_info.get("source_url", ""),
                    "http_status": source_info.get("http_status", ""),
                    "sha256": source_info["source_sha256"],
                    "retrieval_reason": "",
                    "duplicate_source": duplicate,
                }
            if extension == "pdf":
                fulltext_value, extraction_note = extract_pdf(original, stage / "fulltext.md", use_ocr=use_ocr)
                if extraction_note and fulltext_value != "none":
                    source_info["extraction_note"] = extraction_note
                if fulltext_value == "none":
                    source_info["retrieval_note"] = extraction_note
            elif extension in {"txt", "md"} and source_suffix in {".txt", ".md", ".markdown"}:
                content = original.read_text(encoding="utf-8", errors="replace")
                write_pages(stage / "fulltext.md", [content])
                fulltext_value = "text"
                generated_note = f"non-PDF body ({source_info.get('content_type') or 'unknown'}); no text extracted"
                if source_info.get("retrieval_note") == generated_note:
                    source_info.pop("retrieval_note")
            elif document_format:
                try:
                    expected_extension = {"html": "html", "jats": "xml", "text": "txt"}[document_format]
                    if extension != expected_extension:
                        raise ValueError(f"expected {document_format} full text, received {extension}")
                    extract_fulltext_document(original, stage / "fulltext.md", document_format)
                    fulltext_value = "text"
                    source_info.pop("retrieval_note", None)
                    source_info["extraction_note"] = (
                        f"Explicitly selected {document_format} full text, linearized as one logical page; "
                        "original document remains authoritative for formulas and tables."
                    )
                except (ValueError, UnicodeError) as exc:
                    source_info["retrieval_note"] = f"{document_format} extraction failed: {exc}"
        metadata = package_metadata(candidate, reason, slug, access, fulltext_value, source_info)
        note_content = paper_note(metadata)
        (stage / "paper.md").write_text(note_content, encoding="utf-8")
        destination = kb / "papers" / slug
        archive = {}
        if promotion:
            prior = destination / "paper.md"
            prior_bytes = prior.read_bytes()
            existing_content = prior_bytes.decode("utf-8")
            history = kb / ".history"
            if history.is_symlink():
                raise ValueError("note history directory is a symlink")
            history.mkdir(mode=0o700, exist_ok=True)
            # Save the exact old note before swapping packages. Never re-use old
            # locators or read status for a newly extracted source.
            fd, name = tempfile.mkstemp(dir=history, prefix=f"{slug}-", suffix=".md")
            try:
                with os.fdopen(fd, "wb") as backup:
                    backup.write(prior_bytes)
                    backup.flush()
                    os.fsync(backup.fileno())
            except BaseException:
                Path(name).unlink(missing_ok=True)
                raise
            archive["previous_note"] = str(Path(".history") / Path(name).name)
            if note_body(existing_content) != note_body(note_content):
                print(f"WARNING: {slug}: replacing existing note body, "
                      f"saved {archive['previous_note']}", file=sys.stderr)
            old = unique_staging_path(staging_root, f"{slug}-old")
            os.rename(destination, old)
            try:
                os.rename(stage, destination)
            except BaseException:
                os.rename(old, destination)
                raise
            try:
                shutil.rmtree(old)
            except OSError as exc:
                print(f"WARNING: could not remove old package {old}: {exc}", file=sys.stderr)
        else:
            os.rename(stage, destination)
        remove_empty_staging(staging_root)
        return {
            "access": access, "fulltext": fulltext_value,
            "source_url": source_info.get("source_url", ""),
            "http_status": source_info.get("http_status", ""),
            "sha256": source_info.get("source_sha256", ""),
            "retrieval_reason": source_info.get("retrieval_note", ""), **archive,
        }
    except BaseException:
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)
        remove_empty_staging(staging_root)
        raise


def result_record(candidate_id: str, result: str, reason: str, slug: str = "", **fields: Any) -> dict[str, Any]:
    record = {
        "id": candidate_id, "result": result, "slug": slug,
        "access": "", "fulltext": "", "source_url": "", "http_status": "",
        "sha256": "", "reason": reason,
    }
    record.update(fields)
    return record


def command_ingest(args: argparse.Namespace) -> int:
    try:
        candidates = read_jsonl(args.candidates)
        decisions = read_jsonl(args.decisions)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    candidate_ids = [text(item.get("id")) for item in candidates]
    problems: list[str] = []
    if any(not item for item in candidate_ids):
        problems.append("candidates with missing IDs")
    duplicate_candidates = sorted({item for item in candidate_ids if candidate_ids.count(item) > 1})
    if duplicate_candidates:
        problems.append(f"duplicate candidate IDs: {', '.join(duplicate_candidates)}")
    by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for decision in decisions:
        by_id[text(decision.get("id"))].append(decision)
    missing = [item for item in candidate_ids if len(by_id[item]) == 0]
    duplicates = [item for item in candidate_ids if len(by_id[item]) > 1]
    extras = sorted(set(by_id) - set(candidate_ids))
    invalid = []
    for item in candidate_ids:
        if len(by_id[item]) == 1:
            decision = by_id[item][0]
            if not isinstance(decision.get("accept"), bool) or not text(decision.get("reason")):
                invalid.append(item)
    if missing:
        problems.append(f"missing decisions: {', '.join(missing)}")
    if duplicates:
        problems.append(f"duplicate decisions: {', '.join(duplicates)}")
    if extras:
        problems.append(f"unknown decision IDs: {', '.join(extras)}")
    if invalid:
        problems.append(f"invalid decisions: {', '.join(invalid)}")
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    structure_errors = kb_structure_errors(args.kb)
    if structure_errors:
        for error in structure_errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    try:
        with kb_lock(args.kb, shared=False, timeout=getattr(args, "lock_timeout", None)):
            structure_errors = kb_structure_errors(args.kb)
            if structure_errors:
                for error in structure_errors:
                    print(f"ERROR: {error}", file=sys.stderr)
                return 1
            try:
                prior_results = read_jsonl(args.results) if args.results.exists() else []
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 1
            return _ingest_locked(args, candidates, by_id, prior_results)
    except KBLockTimeoutError as exc:
        print(str(exc), file=sys.stderr)
        return KB_LOCK_BUSY_EXIT
    except (KBLockError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _ingest_locked(
    args: argparse.Namespace,
    candidates: list[dict[str, Any]],
    by_id: dict[str, list[dict[str, Any]]],
    prior_results: list[dict[str, Any]],
) -> int:
    papers = kb_papers(args.kb)
    doi_map, arxiv_map, _ = identity_maps(papers)
    hashes = {text(data.get("source_sha256")): slug for slug, data in papers.items() if text(data.get("source_sha256"))}
    occupied = set(papers)
    args.results.parent.mkdir(parents=True, exist_ok=True)
    exit_code = 0
    completed_ids = {
        text(record.get("id")) for record in prior_results
        if text(record.get("id")) and text(record.get("result")) != "error"
    }
    with args.results.open("a", encoding="utf-8") as output:
        for candidate in candidates:
            candidate_id = text(candidate.get("id"))
            if candidate_id in completed_ids:
                print(f"{candidate_id} skipped (already in results)")
                continue
            decision = by_id[candidate_id][0]
            reason = text(decision.get("reason"))
            if not decision["accept"]:
                record = result_record(candidate_id, "rejected", reason)
            elif candidate.get("identifier_conflict"):
                record = result_record(candidate_id, "error", "resolve conflicting identifiers before ingest")
                exit_code = 1
            else:
                promotion_slug = text(candidate.get("slug"))
                if promotion_slug and not (text(candidate.get("file")) or text(candidate.get("oa_url"))):
                    record = result_record(candidate_id, "error", "promotion requires a file or oa_url", promotion_slug)
                    exit_code = 1
                    output.write(json.dumps(record, ensure_ascii=False) + "\n")
                    print(f"{candidate_id} error {promotion_slug}: {record['reason']}")
                    continue
                promotion = False
                if promotion_slug:
                    existing = papers.get(promotion_slug)
                    if not existing:
                        record = result_record(candidate_id, "error", "promotion slug does not exist", promotion_slug)
                        exit_code = 1
                        output.write(json.dumps(record, ensure_ascii=False) + "\n")
                        print(f"{candidate_id} error {promotion_slug}: {record['reason']}")
                        continue
                    if text(existing.get("fulltext")) != "none" and candidate.get("replace") is not True:
                        record = result_record(
                            candidate_id, "error",
                            'promotion target has extracted text; set "replace": true to replace it',
                            promotion_slug,
                        )
                        exit_code = 1
                        output.write(json.dumps(record, ensure_ascii=False) + "\n")
                        print(f"{candidate_id} error {promotion_slug}: {record['reason']}")
                        continue
                    promotion = True
                    slug = promotion_slug
                    candidate_for_build = dict(existing)
                    for key in ("title", "authors", "year", "venue", "type", "doi", "arxiv", "url", "oa_url", "relation", "fulltext_format", "ocr"):
                        if text(candidate.get(key)):
                            candidate_for_build[key] = candidate[key]
                    for key in ("id", "file", "slug"):
                        candidate_for_build[key] = candidate.get(key, "")
                    corrections = candidate.get("previous_identifiers", {})
                    conflict = ""
                    for key, normalizer, owners in (
                        ("doi", normalize_doi, doi_map),
                        ("arxiv", normalize_arxiv, arxiv_map),
                    ):
                        identifier = normalizer(candidate_for_build.get(key))
                        owner = owners.get(identifier) if identifier else None
                        if owner and owner != slug:
                            conflict = f"promotion {key} is already owned by {owner}"
                            break
                        old = normalizer(existing.get(key))
                        if old and identifier != old and (
                            not isinstance(corrections, dict) or normalizer(corrections.get(key)) != old
                        ):
                            conflict = f"promotion changes existing {key} without matching previous_identifiers"
                            break
                    if conflict:
                        record = result_record(candidate_id, "error", conflict, promotion_slug)
                        exit_code = 1
                        output.write(json.dumps(record, ensure_ascii=False) + "\n")
                        print(f"{candidate_id} error {promotion_slug}: {record['reason']}")
                        continue
                else:
                    doi = normalize_doi(candidate.get("doi"))
                    arxiv = normalize_arxiv(candidate.get("arxiv"))
                    owners = {doi_map.get(doi), arxiv_map.get(arxiv)} - {None}
                    if owners:
                        owner = sorted(owners)[0]
                        existing = papers[owner]
                        old_doi = normalize_doi(existing.get("doi"))
                        old_arxiv = normalize_arxiv(existing.get("arxiv"))
                        if (len(owners) > 1 or (doi and old_doi and doi != old_doi)
                                or (arxiv and old_arxiv and arxiv != old_arxiv)):
                            record = result_record(candidate_id, "error", "identifiers conflict with existing work", owner)
                            exit_code = 1
                        else:
                            record = result_record(candidate_id, "already_in_kb", reason, owner,
                                                   access=text(existing.get("access")), fulltext=text(existing.get("fulltext")))
                        output.write(json.dumps(record, ensure_ascii=False) + "\n")
                        print(f"{candidate_id} {record['result']} {owner}")
                        continue
                    slug = make_slug(candidate, occupied)
                    candidate_for_build = candidate
                try:
                    built = build_package(args.kb, candidate_for_build, reason, slug, hashes, promotion)
                    result_reason = built.pop("retrieval_reason") or reason
                    duplicate = built.pop("duplicate_source", "")
                    digest = built["sha256"]
                    if duplicate:
                        if not promotion:
                            occupied.discard(slug)
                        record = result_record(candidate_id, f"duplicate_source_of {duplicate}", result_reason, duplicate, **built)
                    else:
                        result_value = "promoted" if promotion else "created"
                        record = result_record(candidate_id, result_value, result_reason, slug, **built)
                        data = frontmatter(args.kb / "papers" / slug / "paper.md")
                        papers[slug] = data
                        if promotion:
                            for owners in (doi_map, arxiv_map, hashes):
                                for identifier, owner in list(owners.items()):
                                    if owner == slug:
                                        del owners[identifier]
                        doi = normalize_doi(data.get("doi"))
                        arxiv = normalize_arxiv(data.get("arxiv"))
                        if doi:
                            doi_map[doi] = slug
                        if arxiv:
                            arxiv_map[arxiv] = slug
                        if digest:
                            hashes[digest] = slug
                except Exception as exc:
                    if not promotion:
                        occupied.discard(slug)
                    record = result_record(candidate_id, "error", str(exc), slug)
                    exit_code = 1
            output.write(json.dumps(record, ensure_ascii=False) + "\n")
            if record["result"].startswith("duplicate_source_of "):
                print(f"{candidate_id} {record['result']}: {record['reason']}")
            else:
                print(f"{candidate_id} {record['result']} {record['slug'] or '-'}: {record['reason']}")
    return exit_code


def bib_escape(value: Any) -> str:
    clean = text(value).replace("\n", " ")
    return re.sub(r"([&%#_])", r"\\\1", clean)


def generate_derived(kb: Path, papers: dict[str, dict[str, Any]]) -> None:
    groups = [
        ("Full text", lambda data: text(data.get("fulltext")) != "none"),
        ("Artifacts without text", lambda data: text(data.get("access")) != "none" and text(data.get("fulltext")) == "none"),
        ("Not retrieved", lambda data: text(data.get("access")) == "none"),
    ]
    lines = ["# Literature index", ""]
    for heading, predicate in groups:
        lines.extend([f"## {heading}", ""])
        for slug, data in sorted(papers.items()):
            if predicate(data):
                suffix = ""
                if heading == "Not retrieved":
                    details = ([f"doi:{normalize_doi(data.get('doi'))}"] if normalize_doi(data.get("doi")) else [])
                    if text(data.get("url")):
                        details.append(text(data.get("url")))
                    suffix = f" {'; '.join(details)}" if details else ""
                authors = text(data.get("authors"))
                year = text(data.get("year"))
                byline = f"{authors} ({year})".strip() if year else authors
                publication = ", ".join(filter(None, (byline, text(data.get("venue")))))
                entry = " — ".join(filter(None, (f"- [[{slug}]]", text(data.get("title")), publication)))
                lines.append(entry + ("" if entry.endswith((".", "?", "!")) else ".") + suffix)
        lines.append("")
    atomic_write_text(kb / "index.md", "\n".join(lines))

    entries: list[str] = []
    kinds = {
        "article": "article", "proceedings": "inproceedings", "chapter": "incollection",
        "book": "book", "thesis": "phdthesis",
    }
    for slug, data in sorted(papers.items()):
        kind = kinds.get(text(data.get("type")), "misc")
        fields: list[tuple[str, str]] = []
        title_value = bib_escape(data.get("title"))
        if title_value:
            fields.append(("title", "{" + title_value + "}"))
        if text(data.get("authors")):
            fields.append(("author", bib_escape(data.get("authors"))))
        if text(data.get("year")):
            fields.append(("year", bib_escape(data.get("year"))))
        venue = bib_escape(data.get("venue"))
        if venue and kind == "article":
            fields.append(("journal", venue))
        elif venue and kind == "inproceedings":
            fields.append(("booktitle", venue))
        doi = normalize_doi(data.get("doi"))
        arxiv = normalize_arxiv(data.get("arxiv"))
        if doi:
            fields.append(("doi", doi))
        if arxiv:
            fields.extend((("eprint", arxiv), ("archiveprefix", "arXiv")))
        if text(data.get("url")):
            fields.append(("url", text(data.get("url"))))
        entry = [f"@{kind}{{{slug},"] + [f"  {key} = {{{value}}}," for key, value in fields] + ["}"]
        entries.append("\n".join(entry))
    atomic_write_text(kb / "references.bib", "\n\n".join(entries) + ("\n" if entries else ""))


def rate_lock(host: str, interval: float, cooldown: float | None = None) -> None:
    root = Path.home() / ".cache" / "lit" / "rate"
    root.mkdir(parents=True, exist_ok=True)
    handle = (root / re.sub(r"[^a-zA-Z0-9.-]", "_", host)).open("a+", encoding="utf-8")
    deadline = time.monotonic() + 30
    locked = False
    try:
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("rate lock timeout")
                time.sleep(0.05)
        handle.seek(0)
        try:
            last_request = float(handle.read().strip() or "0")
        except ValueError:
            last_request = 0
        if cooldown is None:
            elapsed = time.monotonic() - last_request
            delay = min(max(0.0, interval - elapsed), 30.0)
            time.sleep(delay)
            timestamp = time.monotonic()
        else:
            timestamp = max(last_request, time.monotonic() + cooldown - interval)
        handle.seek(0)
        handle.truncate()
        handle.write(str(timestamp))
        handle.flush()
    finally:
        if locked:
            fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_after_seconds(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(value)
            return max(0.0, parsed.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError):
            return None


def resolve_s2_api_key(scheme: str, host: str) -> str:
    test_semantic_host = os.environ.get("LIT_TEST_S2_HOST", "").strip().lower()
    test_key_file = os.environ.get("LIT_S2_KEY_FILE", "")
    use_key = (
        scheme == "https" and host == "api.semanticscholar.org"
    ) or (
        bool(test_semantic_host and test_key_file) and host == test_semantic_host
    )
    if not use_key:
        return ""
    key_file = Path(test_key_file or Path.home() / ".config" / "lit" / "semantic-scholar.key")
    try:
        return key_file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError, ValueError):
        return ""


def command_get(args: argparse.Namespace) -> int:
    try:
        parsed = urlparse(args.url)
    except ValueError:
        parsed = None
    if parsed is None or parsed.scheme not in {"http", "https"} or not parsed.hostname:
        print("GET ERROR 0 invalid-host", file=sys.stderr)
        return 1
    host = parsed.hostname.lower()
    test_semantic_host = os.environ.get("LIT_TEST_S2_HOST", "").strip().lower()
    allowed_test_hosts = {
        item.strip().lower()
        for item in os.environ.get("LIT_TEST_ALLOWED_HOSTS", "").split(",")
        if item.strip()
    }
    if test_semantic_host:
        allowed_test_hosts.add(test_semantic_host)
    is_test_loopback = host in allowed_test_hosts and host in LOOPBACK_TEST_HOSTS
    is_scholarly = parsed.scheme == "https" and host in GET_INTERVALS
    if not (is_scholarly or is_test_loopback):
        print(f"GET ERROR 0 disallowed-host:{host}", file=sys.stderr)
        return 1
    try:
        interval = float(os.environ.get("LIT_TEST_GET_INTERVAL", GET_INTERVALS.get(host, 1.0)))
    except ValueError:
        print(f"GET ERROR 0 {host}", file=sys.stderr)
        return 1
    headers = {"User-Agent": build_api_user_agent()}
    s2_key = resolve_s2_api_key(parsed.scheme, host)
    if s2_key:
        headers["x-api-key"] = s2_key
    opener = build_opener(NoRedirect())
    status: int | str = "ERROR"
    body = b""
    for attempt in range(4):
        try:
            try:
                rate_lock(host, max(0.0, interval))
            except TimeoutError:
                pass
            request = Request(args.url, headers=headers)
            response = opener.open(request, timeout=60)
            with response:
                body = response.read()
                status = response.status
            break
        except HTTPError as exc:
            status = exc.code
            retry_after = retry_after_seconds(exc.headers.get("Retry-After"))
            exc.close()
            if status != 429 and not 500 <= status <= 599:
                break
            backoff = min(30.0, retry_after if retry_after is not None else 2 ** attempt)
            try:
                rate_lock(host, max(0.0, interval), backoff)
            except (OSError, TimeoutError):
                pass
            if attempt == 3:
                break
            time.sleep(backoff)
        except (OSError, URLError, TimeoutError, http.client.HTTPException, ValueError):
            status = "ERROR"
            body = b""
            break
    if isinstance(status, int) and 200 <= status <= 299:
        try:
            if args.out:
                args.out.write_bytes(body)
            else:
                stream = getattr(sys.stdout, "buffer", sys.stdout)
                try:
                    stream.write(body)
                except TypeError:
                    stream.write(body.decode("utf-8", errors="replace"))
                stream.flush()
        except OSError:
            print(f"GET ERROR 0 {host}", file=sys.stderr)
            return 1
        print(f"GET {status} {len(body)} {host}", file=sys.stderr)
        return 0
    print(f"GET {status} 0 {host}", file=sys.stderr)
    return 1


def command_check(args: argparse.Namespace) -> int:
    kb = args.kb.absolute()
    structure_errors = kb_structure_errors(kb)
    if structure_errors:
        for error in structure_errors:
            print(f"ERROR: {error}")
        print("WARNING: unread packages: 0")
        print(f"KB_CHECK=errors={len(structure_errors)}")
        print("UNREAD=0")
        print("READ_UNCITED=0")
        return 1
    try:
        with kb_lock(kb, shared=False, timeout=getattr(args, "lock_timeout", None)):
            return _check_locked(kb)
    except KBLockTimeoutError as exc:
        print(str(exc), file=sys.stderr)
        return KB_LOCK_BUSY_EXIT
    except (KBLockError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _check_locked(kb: Path) -> int:
    errors: list[str] = []
    warnings: list[str] = []
    papers: dict[str, dict[str, Any]] = {}
    page_counts: dict[str, int] = {}
    doi_owner: dict[str, str] = {}
    arxiv_owner: dict[str, str] = {}
    structure_errors = kb_structure_errors(kb)
    if structure_errors:
        for error in structure_errors:
            print(f"ERROR: {error}")
        print("WARNING: unread packages: 0")
        print(f"KB_CHECK=errors={len(structure_errors)}")
        print("UNREAD=0")
        print("READ_UNCITED=0")
        return 1
    allowed_links = {"AGENTS.md": "README.md", "CLAUDE.md": "README.md"}
    for path in sorted(kb.rglob("*")):
        if path.is_symlink():
            relative = str(path.relative_to(kb))
            if relative not in allowed_links or os.readlink(path) != allowed_links[relative]:
                errors.append(f"{relative}: symlinks are not allowed")
    staging = kb / ".staging"
    if staging.is_dir():
        for entry in staging.iterdir():
            errors.append(f".staging/{entry.name}: leftover staging entry")

    paper_root = kb / "papers"
    for directory in sorted(item for item in paper_root.iterdir() if item.is_dir() and not item.is_symlink()):
            slug = directory.name
            note = directory / "paper.md"
            if not note.is_file() or note.is_symlink():
                errors.append(f"papers/{slug}/paper.md: regular file is missing")
                continue
            try:
                data = frontmatter(note)
            except (OSError, UnicodeError, yaml.YAMLError, ValueError) as exc:
                errors.append(f"papers/{slug}/paper.md: {exc}")
                continue
            papers[slug] = data
            missing = sorted(
                {key for key in REQUIRED_PRESENT if key not in data}
                | {key for key in REQUIRED_NONEMPTY if not text(data.get(key))}
            )
            if missing:
                errors.append(f"papers/{slug}/paper.md: missing required keys: {', '.join(missing)}")
            if text(data.get("slug")) != slug:
                errors.append(f"papers/{slug}/paper.md: slug does not match directory")
            for key, allowed in (("type", TYPES), ("access", ACCESSES), ("fulltext", FULLTEXTS), ("status", STATUSES)):
                if text(data.get(key)) not in allowed:
                    errors.append(f"papers/{slug}/paper.md: invalid {key}: {text(data.get(key)) or '<empty>'}")
            for key, normalizer, owners in (("doi", normalize_doi, doi_owner), ("arxiv", normalize_arxiv, arxiv_owner)):
                value = normalizer(data.get(key))
                if value:
                    if value in owners:
                        errors.append(f"papers/{slug}/paper.md: duplicate {key} also used by {owners[value]}")
                    else:
                        owners[value] = slug

            access = text(data.get("access"))
            fulltext_value = text(data.get("fulltext"))
            matches = list(directory.glob("original.*"))
            originals = [item for item in matches if item.is_file() and not item.is_symlink()]
            for item in matches:
                if item not in originals:
                    errors.append(f"papers/{slug}/{item.name}: original must be a regular file")
            fulltext_path = directory / "fulltext.md"
            if access == "none" and (matches or fulltext_path.exists() or fulltext_path.is_symlink()):
                errors.append(f"papers/{slug}: access none package contains source artifacts")
            if access in {"open", "user-supplied"} and len(originals) != 1:
                errors.append(f"papers/{slug}: access {access} requires exactly one original")
            if len(originals) > 1:
                errors.append(f"papers/{slug}: multiple originals")
            if originals:
                original = originals[0]
                try:
                    size = original.stat().st_size
                    actual_hash = sha256(original)
                except OSError as exc:
                    errors.append(f"papers/{slug}/{original.name}: {exc}")
                else:
                    if size == 0:
                        errors.append(f"papers/{slug}/{original.name}: original is empty")
                    if original.name == "original.pdf" and not read_prefix(original, 5).startswith(b"%PDF-"):
                        errors.append(f"papers/{slug}/original.pdf: PDF signature is missing")
                    if actual_hash != text(data.get("source_sha256")).lower():
                        errors.append(f"papers/{slug}: source_sha256 mismatch")
            if fulltext_value == "none" and (fulltext_path.exists() or fulltext_path.is_symlink()):
                errors.append(f"papers/{slug}: fulltext none but fulltext.md is present")
            elif fulltext_value != "none" and not fulltext_path.is_file():
                errors.append(f"papers/{slug}: fulltext {fulltext_value} but fulltext.md is missing")
            if fulltext_path.is_file() and not fulltext_path.is_symlink():
                extraction = fulltext_path.read_text(encoding="utf-8", errors="replace")
                if data.get("status") == "read" and not PAGE_RE.sub("", extraction).strip():
                    errors.append(f"papers/{slug}/fulltext.md: read package has no extracted content")
                markers = [int(value) for value in PAGE_RE.findall(extraction)]
                if not markers:
                    errors.append(f"papers/{slug}/fulltext.md: no page markers")
                elif markers != list(range(1, len(markers) + 1)):
                    errors.append(f"papers/{slug}/fulltext.md: page markers are not consecutive")
                page_counts[slug] = len(markers)
            else:
                page_counts[slug] = 0
            if text(data.get("type")) in {"book", "thesis"} and 0 < page_counts[slug] < 30:
                warnings.append(
                    f"{slug}: possible preview or excerpt ({page_counts[slug]} pages for type {text(data.get('type'))})"
                )

    documents: list[Path] = []
    for slug in papers:
        documents.append(kb / "papers" / slug / "paper.md")
    synthesis_documents: list[Path] = []
    for folder in ("topics", "runs"):
        root = kb / folder
        if not root.is_symlink() and root.is_dir():
            found = [path for path in root.glob("**/*.md") if path.is_file() and not path.is_symlink()]
            documents.extend(found)
            synthesis_documents.extend(found)
    synthesis_citations: set[str] = set()
    note_pages: dict[str, set[int]] = defaultdict(set)
    for document in documents:
        relative = document.relative_to(kb)
        body = document.read_text(encoding="utf-8", errors="replace")
        if document not in synthesis_documents:
            body = note_body(body)
        for match in REF_RE.finditer(body):
            slug = match.group(1)
            if document in synthesis_documents:
                synthesis_citations.add(slug)
            if slug not in papers:
                errors.append(f"{relative}: [[{slug}]] does not resolve")
                continue
            if not LOCATOR_PREFIX.match(body, match.end()):
                continue
            own_note = document == kb / "papers" / slug / "paper.md"
            locator = LOCATOR.match(body, match.end())
            if not locator:
                if (own_note and papers[slug].get("status") == "unread"
                        and body.startswith(" p.N\x60", match.end())):
                    continue
                errors.append(f"{relative}: [[{slug}]] has a malformed page range or locator")
                continue
            start, separator, end = locator.groups()
            if own_note:
                note_pages[slug].add(int(start))
            if document in synthesis_documents and text(papers[slug].get("status")) != "read":
                errors.append(f"{relative}: [[{slug}]] page citation requires status read")
            if not 1 <= int(start) <= page_counts.get(slug, 0):
                errors.append(f"{relative}: [[{slug}]] p.{start} exceeds {page_counts.get(slug, 0)} pages")
            if separator and end:
                if int(start) >= int(end):
                    errors.append(f"{relative}: [[{slug}]] p.{start}{separator}{end} is not an increasing page range")
                if int(end) < 1 or int(end) > page_counts.get(slug, 0):
                    errors.append(f"{relative}: [[{slug}]] p.{start}{separator}{end} exceeds {page_counts.get(slug, 0)} pages")

    for slug, data in papers.items():
        if text(data.get("status")) != "read":
            continue
        note_path = kb / "papers" / slug / "paper.md"
        body = note_body(note_path.read_text(encoding="utf-8", errors="replace"))
        if text(data.get("fulltext")) == "none":
            errors.append(f"papers/{slug}/paper.md: status read requires full text")
        if "<!-- unread -->" in body or re.search(r"(?m)^Unread\.\s*$", body):
            errors.append(f"papers/{slug}/paper.md: status read still contains the unread placeholder")
        located_pages = note_pages[slug]
        page_count = page_counts.get(slug, 0)
        if page_count == 1 and not located_pages:
            errors.append(f"papers/{slug}/paper.md: status read requires a p.1 locator")
        elif page_count >= 2 and (len(located_pages) < 2 or not any(page > 1 for page in located_pages)):
            errors.append(f"papers/{slug}/paper.md: status read requires locators on two distinct pages including one after p.1")

    unread = sum(text(data.get("status")) == "unread" for data in papers.values())
    read_uncited = sum(
        text(data.get("status")) == "read" and slug not in synthesis_citations
        for slug, data in papers.items()
    )
    if not errors:
        generate_derived(kb, papers)
    for error in errors:
        print(f"ERROR: {error}")
    print(f"WARNING: unread packages: {unread}")
    for warning in warnings:
        print(f"WARNING: {warning}")
    if errors:
        print(f"KB_CHECK=errors={len(errors)}")
    else:
        print("KB_CHECK=ok")
    print(f"UNREAD={unread}")
    print(f"READ_UNCITED={read_uncited}")
    return 1 if errors else 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="lit.py", description="Maintain a literature knowledge base.")
    commands = result.add_subparsers(dest="command", required=True, help="operation to run")
    init_parser = commands.add_parser(
        "init", help="initialize a project knowledge base",
        description="Initialize a project knowledge base.",
    )
    init_parser.add_argument("project", type=Path, help="project directory")
    init_parser.add_argument("--lock-timeout", type=float, default=None, help="seconds to wait for the project lock")
    init_parser.set_defaults(function=command_init)
    dedup_parser = commands.add_parser(
        "dedup", help="deduplicate researcher lane files",
        description="Deduplicate researcher lane files.",
    )
    dedup_parser.add_argument("--kb", type=Path, required=True, help="knowledge-base directory")
    dedup_parser.add_argument("--prefix", required=True, help="stable candidate ID prefix")
    dedup_parser.add_argument("--out", type=Path, required=True, help="output candidates JSON Lines file")
    dedup_parser.add_argument("--lock-timeout", type=float, default=None, help="seconds to wait for the KB lock")
    dedup_parser.add_argument("lanes", type=Path, nargs="+", help="researcher lane JSON Lines files")
    dedup_parser.set_defaults(function=command_dedup)
    ingest_parser = commands.add_parser(
        "ingest", help="ingest adjudicated candidates",
        description="Ingest adjudicated candidates.",
    )
    ingest_parser.add_argument("--kb", type=Path, required=True, help="knowledge-base directory")
    ingest_parser.add_argument("--candidates", type=Path, required=True, help="deduplicated candidates JSON Lines file")
    ingest_parser.add_argument("--decisions", type=Path, required=True, help="adjudication decisions JSON Lines file")
    ingest_parser.add_argument("--results", type=Path, required=True, help="append-only results JSON Lines file")
    ingest_parser.add_argument("--lock-timeout", type=float, default=None, help="seconds to wait for the KB lock")
    ingest_parser.set_defaults(function=command_ingest)
    check_parser = commands.add_parser(
        "check", help="validate and regenerate derived files",
        description="Validate the knowledge base and regenerate derived files.",
    )
    check_parser.add_argument("kb", type=Path, help="knowledge-base directory")
    check_parser.add_argument("--lock-timeout", type=float, default=None, help="seconds to wait for the KB lock")
    check_parser.set_defaults(function=command_check)
    get_parser = commands.add_parser(
        "get", help="make a paced scholarly HTTP GET",
        description="Make a paced scholarly HTTP GET.",
    )
    get_parser.add_argument("url", help="HTTP or HTTPS URL")
    get_parser.add_argument("--out", type=Path, help="write the response body to a file")
    get_parser.set_defaults(function=command_get)
    return result


def main(argv: list[str] | None = None) -> int:
    values = sys.argv[1:] if argv is None else argv
    if values and values[0] == "_extract-pymupdf":
        if len(values) not in {3, 4} or (len(values) == 4 and values[3] != "--ocr"):
            return 2
        return pymupdf_worker(Path(values[1]), Path(values[2]), use_ocr=len(values) == 4)
    args = parser().parse_args(values)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
