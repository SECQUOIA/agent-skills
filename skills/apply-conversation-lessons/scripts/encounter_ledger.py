#!/usr/bin/env python3
"""Shared encounter ledger and lifecycle-hook adapter for SECQUOIA skills.

Encounter history stores rule identifiers, workflow labels, agent names, outcomes,
skill revisions, and optional runtime labels. Runtime labels describe each observed
event, not which model caused a whole deduplicated episode. Transient hook state
uses hashed lifecycle identifiers. The runner never reads or persists prompts or
transcripts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

INSTALLATION_ID = "secquoia-encounter-ledger"
DEFAULT_DEDUPE_HOURS = 24
DEFAULT_REPORT_DAYS = 30
DEFAULT_MIN_ENCOUNTERS = 3
HOOK_STATE_RETENTION_DAYS = 30
MAX_NESTED_SHELL_DEPTH = 32
MAX_TOOL_RESPONSE_SCAN_CHARS = 32_000
RUNTIME_FIELDS = ("model", "reasoning_effort", "client_version", "harness_version")
OUTCOME_RANK = {"passed": 0, "prevented": 1, "escaped": 2}

RULES = {
    "GH-LIVE-STATE-001": {
        "skill": "gh-workflow-conventions",
        "severity": "medium",
        "description": "A GitHub write needs a separate successful live-state read first.",
    },
    "GH-WRITE-READBACK-001": {
        "skill": "gh-workflow-conventions",
        "severity": "medium",
        "description": "A successful GitHub write needs a separate readback before stopping.",
    },
}

READ_ACTIONS = {
    "pr": {"checks", "checkout", "diff", "list", "status", "view"},
    "issue": {"list", "status", "view"},
    "repo": {"clone", "list", "view"},
    "run": {"download", "list", "view", "watch"},
    "release": {"download", "list", "view"},
    "workflow": {"list", "view"},
    "label": {"list"},
    "secret": {"list"},
    "variable": {"list"},
    "search": {"code", "commits", "issues", "prs", "repos"},
}

WRITE_ACTIONS = {
    "pr": {
        "close",
        "comment",
        "create",
        "edit",
        "lock",
        "merge",
        "ready",
        "reopen",
        "review",
        "unlock",
    },
    "issue": {
        "close",
        "comment",
        "create",
        "delete",
        "develop",
        "edit",
        "lock",
        "pin",
        "reopen",
        "transfer",
        "unlock",
        "unpin",
    },
    "release": {"create", "delete", "delete-asset", "edit", "upload"},
    "repo": {
        "archive",
        "create",
        "delete",
        "deploy-key",
        "edit",
        "fork",
        "rename",
        "set-default",
        "sync",
        "unarchive",
    },
    "workflow": {"disable", "enable", "run"},
    "run": {"cancel", "delete", "rerun"},
    "label": {"clone", "create", "delete", "edit"},
    "secret": {"delete", "set"},
    "variable": {"delete", "set"},
}

TARGETED_ACTIONS = {
    "pr": (READ_ACTIONS["pr"] | WRITE_ACTIONS["pr"]) - {"list", "status", "create"},
    "issue": (READ_ACTIONS["issue"] | WRITE_ACTIONS["issue"])
    - {"list", "status", "create"},
    "release": (READ_ACTIONS["release"] | WRITE_ACTIONS["release"]) - {"list"},
    "run": (READ_ACTIONS["run"] | WRITE_ACTIONS["run"]) - {"list"},
    "workflow": (READ_ACTIONS["workflow"] | WRITE_ACTIONS["workflow"]) - {"list"},
    "repo": (READ_ACTIONS["repo"] | WRITE_ACTIONS["repo"]) - {"list", "create"},
    "label": WRITE_ACTIONS["label"] - {"clone"},
    "secret": WRITE_ACTIONS["secret"],
    "variable": WRITE_ACTIONS["variable"],
}

IGNORED_GROUPS = {
    "--help",
    "--version",
    "-h",
    "alias",
    "auth",
    "completion",
    "config",
    "extension",
    "help",
    "version",
}

FLAGS_WITH_VALUES = {
    "--body",
    "--body-file",
    "--hostname",
    "--field",
    "--input",
    "--jq",
    "--method",
    "--repo",
    "--raw-field",
    "--template",
    "--title",
    "--user",
    "-F",
    "-H",
    "-R",
    "-f",
    "-X",
}

# Common gh flags that consume the next token as their value. Positional
# target extraction must skip these so a flag placed before the target
# ("gh pr comment --repo o/r 11") keys the same object as the flag-after
# form ("gh pr comment 11 --repo o/r").
GH_VALUE_FLAGS = FLAGS_WITH_VALUES | {
    "--add-assignee",
    "--add-label",
    "--add-project",
    "--add-reviewer",
    "--assignee",
    "--attempt",
    "--author",
    "--author-email",
    "--base",
    "--branch",
    "--category",
    "--color",
    "--comment",
    "--description",
    "--discussion-category",
    "--head",
    "--homepage",
    "--interval",
    "--job",
    "--json",
    "--label",
    "--limit",
    "--match-head-commit",
    "--milestone",
    "--name",
    "--notes",
    "--notes-file",
    "--notes-start-tag",
    "--output",
    "--pattern",
    "--project",
    "--reason",
    "--ref",
    "--remove-assignee",
    "--remove-label",
    "--remove-project",
    "--remove-reviewer",
    "--reviewer",
    "--search",
    "--state",
    "--subject",
    "--tag",
    "--target",
    "--visibility",
    "--workflow",
    "-A",
    "-B",
    "-L",
    "-S",
    "-a",
    "-b",
    "-i",
    "-l",
    "-n",
    "-q",
    "-t",
}

# Short-flag arity is action-specific in gh. For example, -a is a value for
# pr edit, while boolean --approve is used for pr review. -f is a GraphQL field,
# while boolean --force is used for pr checkout. -m is a milestone value for edit,
# while boolean --merge is used for pr merge.
GH_ACTION_BOOLEAN_FLAGS = {
    ("pr", "checkout"): {"-f"},
    ("pr", "merge"): {"-m", "-s"},
    ("pr", "review"): {"-a", "--comment"},
    ("repo", "edit"): {"--template"},
    ("secret", "delete"): {"--user"},
    ("secret", "list"): {"--user"},
    ("secret", "set"): {"--user"},
    ("workflow", "run"): {"--json"},
}
GH_ACTION_VALUE_FLAGS = {
    ("issue", "close"): {"-c", "-r"},
    ("issue", "edit"): {"-m"},
    ("issue", "lock"): {"-r"},
    ("issue", "reopen"): {"-c"},
    ("label", "create"): {"-c", "-d"},
    ("label", "edit"): {"-c", "-d"},
    ("pr", "close"): {"-c"},
    ("pr", "edit"): {"-m"},
    ("pr", "lock"): {"-r"},
    ("pr", "reopen"): {"-c"},
    ("repo", "create"): {
        "-d",
        "-g",
        "--gitignore",
        "-h",
        "--license",
        "-p",
        "-r",
        "--remote",
        "-s",
        "--source",
        "--team",
    },
    ("repo", "edit"): {"-d", "-h"},
    ("repo", "list"): {"--language", "--topic"},
    ("run", "list"): {"-w"},
    ("run", "rerun"): {"-j"},
    ("run", "view"): {"-j"},
    ("workflow", "run"): {"-r"},
    ("workflow", "view"): {"-r"},
}


@dataclass(frozen=True)
class GhOperation:
    kind: str
    workflow_key: str
    workflow_label: str
    repo_key: str
    summary: str
    read_eligible: bool = False
    # "issue" or "review" when the write creates one comment whose id the
    # response reveals; the readback rule then also accepts a read of that
    # comment by id (repos/{o}/{r}/issues/comments/{id} or pulls/comments/{id}).
    created_comment_kind: str = ""
    # True for workflow dispatches (gh workflow run / POST .../dispatches), which
    # return HTTP 204 without a run ID and verify via workflow/repo run reads.
    workflow_dispatch: bool = False


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def isoformat(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _runtime_id(kind: str, value: Any) -> str:
    encoded = f"{kind}:{value}".encode("utf-8", errors="replace")
    return hashlib.sha256(encoded).hexdigest()[:32]


def _current_runtime_id(value: str) -> bool:
    return re.fullmatch(r"[0-9a-f]{32}", value) is not None


def _current_turn_id(value: str) -> bool:
    return (
        re.fullmatch(r"(?:root|[0-9a-f]{32}):(?:epoch:\d+|[0-9a-f]{32})", value)
        is not None
    )


def _migrate_legacy_hook_state(connection: sqlite3.Connection) -> None:
    """Replace pre-hashing lifecycle identifiers without losing pending state.

    This runs on every connect by design: a mixed-version window (one agent on
    an older script writing raw identifiers into the shared ledger) can add
    legacy rows to an already-migrated database, and the 30-day pruning keeps
    the scanned table small.
    """
    rows = connection.execute("SELECT * FROM hook_activity").fetchall()
    legacy_rows = [
        row
        for row in rows
        if not _current_runtime_id(str(row["session_id"]))
        or not _current_turn_id(str(row["turn_id"]))
    ]
    if not legacy_rows:
        return

    for row in legacy_rows:
        raw_session = str(row["session_id"])
        raw_turn = str(row["turn_id"])
        session_id = (
            raw_session
            if _current_runtime_id(raw_session)
            else _runtime_id("session", raw_session)
        )
        if _current_turn_id(raw_turn):
            turn_id = raw_turn
        elif raw_turn == raw_session:
            session = connection.execute(
                "SELECT epoch FROM hook_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            epoch = int(session["epoch"]) if session else 0
            turn_id = f"root:epoch:{epoch}"
            if session:
                # Pruning runs immediately after migration. Keep a current
                # session row alive when a newer legacy activity row proves
                # that the session is still active.
                connection.execute(
                    """
                    UPDATE hook_sessions
                    SET updated_at = MAX(updated_at, ?)
                    WHERE session_id = ?
                    """,
                    (row["updated_at"], session_id),
                )
        else:
            turn_id = f"root:{_runtime_id('turn', raw_turn)}"
        connection.execute(
            """
            INSERT INTO hook_activity (
                session_id, turn_id, workflow_key, workflow_label, repo_key,
                preflight_seen, pending_write, pending_count, pending_summary,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, turn_id, workflow_key) DO UPDATE SET
                workflow_label = excluded.workflow_label,
                repo_key = excluded.repo_key,
                preflight_seen = MAX(
                    hook_activity.preflight_seen, excluded.preflight_seen
                ),
                pending_write = MAX(
                    hook_activity.pending_write, excluded.pending_write
                ),
                pending_count = MAX(
                    hook_activity.pending_count, excluded.pending_count
                ),
                pending_summary = CASE
                    WHEN excluded.pending_write = 1
                    THEN excluded.pending_summary
                    ELSE hook_activity.pending_summary
                END,
                updated_at = MAX(hook_activity.updated_at, excluded.updated_at)
            """,
            (
                session_id,
                turn_id,
                row["workflow_key"],
                row["workflow_label"],
                row["repo_key"],
                row["preflight_seen"],
                row["pending_write"],
                row["pending_count"],
                row["pending_summary"],
                row["updated_at"],
            ),
        )
        connection.execute(
            """
            DELETE FROM hook_activity
            WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
            """,
            (raw_session, raw_turn, row["workflow_key"]),
        )


def state_directory(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    xdg_state = os.environ.get("XDG_STATE_HOME")
    if xdg_state:
        return Path(xdg_state) / "secquoia-agent-skills"
    return Path.home() / ".local" / "state" / "secquoia-agent-skills"


def connect_database(explicit_state_dir: str | None = None) -> sqlite3.Connection:
    directory = state_directory(explicit_state_dir)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = directory / "encounters.sqlite3"
    connection = sqlite3.connect(database, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=5000")
    mode_row = connection.execute("PRAGMA journal_mode").fetchone()
    current_mode = str(mode_row[0]).lower() if mode_row else ""
    if current_mode != "wal":
        try:
            connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            # Fall back to SQLite's existing journal mode on filesystems or
            # concurrent hook bursts where switching to WAL hits disk I/O or lock errors.
            pass
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS encounters (
            id INTEGER PRIMARY KEY,
            rule_id TEXT NOT NULL,
            workflow_key TEXT NOT NULL,
            workflow_label TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            first_agent TEXT NOT NULL,
            last_agent TEXT NOT NULL,
            agents_json TEXT NOT NULL,
            first_skill_revision TEXT NOT NULL,
            last_skill_revision TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('passed', 'prevented', 'escaped')),
            attempts INTEGER NOT NULL DEFAULT 1,
            detail TEXT NOT NULL DEFAULT '',
            target_resolution TEXT NOT NULL DEFAULT 'legacy'
        );
        CREATE INDEX IF NOT EXISTS encounters_lookup
            ON encounters(rule_id, workflow_key, last_seen);

        -- Existing encounters remain intact. Their historical attempts cannot
        -- be reconstructed as model-specific observations and are not backfilled.
        CREATE TABLE IF NOT EXISTS encounter_observations (
            id INTEGER PRIMARY KEY,
            encounter_id INTEGER NOT NULL REFERENCES encounters(id),
            observed_at TEXT NOT NULL,
            agent TEXT NOT NULL,
            model TEXT,
            reasoning_effort TEXT,
            client_version TEXT,
            harness_version TEXT,
            event TEXT NOT NULL,
            skill_revision TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('passed', 'prevented', 'escaped')),
            target_resolution TEXT NOT NULL DEFAULT 'legacy'
        );
        CREATE INDEX IF NOT EXISTS observations_encounter
            ON encounter_observations(encounter_id);

        CREATE TABLE IF NOT EXISTS hook_activity (
            session_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            workflow_key TEXT NOT NULL,
            workflow_label TEXT NOT NULL,
            repo_key TEXT NOT NULL,
            preflight_seen INTEGER NOT NULL DEFAULT 0,
            pending_write INTEGER NOT NULL DEFAULT 0,
            pending_count INTEGER NOT NULL DEFAULT 0,
            pending_summary TEXT NOT NULL DEFAULT '',
            readback_keys TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (session_id, turn_id, workflow_key)
        );
        CREATE INDEX IF NOT EXISTS hook_activity_turn
            ON hook_activity(session_id, turn_id, pending_write);

        CREATE TABLE IF NOT EXISTS hook_sessions (
            session_id TEXT PRIMARY KEY,
            epoch INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hook_tools (
            session_id TEXT NOT NULL,
            tool_use_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (session_id, tool_use_id)
        );
        CREATE INDEX IF NOT EXISTS hook_tools_turn
            ON hook_tools(session_id, turn_id);

        CREATE TABLE IF NOT EXISTS hook_completed_tools (
            session_id TEXT NOT NULL,
            tool_use_id TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (session_id, tool_use_id)
        );

        -- Attempts are observations, not evidence about publication authority.
        -- Keep them outside encounter opportunities/violations and lesson counts.
        CREATE TABLE IF NOT EXISTS remote_write_observations (
            id INTEGER PRIMARY KEY,
            observed_at TEXT NOT NULL,
            session_id TEXT NOT NULL,
            agent_scope TEXT NOT NULL,
            tool_use_id TEXT,
            agent TEXT NOT NULL,
            reported_role TEXT NOT NULL,
            role_source TEXT NOT NULL,
            operation TEXT NOT NULL,
            skill_revision TEXT NOT NULL,
            runtime_json TEXT NOT NULL,
            UNIQUE (session_id, agent_scope, tool_use_id, operation)
        );
        CREATE INDEX IF NOT EXISTS remote_write_observations_time
            ON remote_write_observations(observed_at);
        """)
    with _write_transaction(connection):
        for pragma_sql, alter_sql in (
            (
                "PRAGMA table_info(encounters)",
                "ALTER TABLE encounters ADD COLUMN target_resolution TEXT NOT NULL DEFAULT 'legacy'",
            ),
            (
                "PRAGMA table_info(encounter_observations)",
                "ALTER TABLE encounter_observations ADD COLUMN target_resolution TEXT NOT NULL DEFAULT 'legacy'",
            ),
        ):
            columns = {row["name"] for row in connection.execute(pragma_sql)}
            if "target_resolution" not in columns:
                connection.execute(alter_sql)
        activity_columns = {
            str(row["name"])
            for row in connection.execute("PRAGMA table_info(hook_activity)").fetchall()
        }
        if "pending_count" not in activity_columns:
            connection.execute(
                "ALTER TABLE hook_activity "
                "ADD COLUMN pending_count INTEGER NOT NULL DEFAULT 0"
            )
        if "readback_keys" not in activity_columns:
            connection.execute(
                "ALTER TABLE hook_activity "
                "ADD COLUMN readback_keys TEXT NOT NULL DEFAULT ''"
            )
    stale_cutoff = isoformat(utc_now() - timedelta(days=HOOK_STATE_RETENTION_DAYS))
    with _write_transaction(connection):
        _migrate_legacy_hook_state(connection)
        for prune_sql in (
            "DELETE FROM hook_activity WHERE updated_at < ?",
            "DELETE FROM hook_tools WHERE updated_at < ?",
            "DELETE FROM hook_sessions WHERE updated_at < ?",
            "DELETE FROM hook_completed_tools WHERE updated_at < ?",
        ):
            connection.execute(prune_sql, (stale_cutoff,))
        connection.execute(
            "DELETE FROM remote_write_observations WHERE observed_at < ?",
            (stale_cutoff,),
        )
    return connection


@contextmanager
def report_database(
    explicit_state_dir: str | None = None,
) -> Iterator[sqlite3.Connection | None]:
    """Open a current ledger view without writing to its state directory."""
    database = state_directory(explicit_state_dir) / "encounters.sqlite3"
    if not database.is_file():
        yield None
        return

    sidecars = tuple(
        database.with_name(f"{database.name}{suffix}") for suffix in ("-wal", "-shm")
    )
    with tempfile.TemporaryDirectory(prefix="secquoia-ledger-report-") as temporary:
        snapshot = Path(temporary) / database.name
        for _ in range(3):
            sidecar_state = tuple(path.exists() for path in sidecars)
            if all(sidecar_state):
                uri = f"{database.resolve().as_uri()}?mode=ro"
                connection = None
                try:
                    connection = sqlite3.connect(uri, uri=True, timeout=2)
                    connection.row_factory = sqlite3.Row
                    connection.execute("PRAGMA query_only=ON")
                    connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
                except sqlite3.OperationalError:
                    if connection is not None:
                        connection.close()
                    continue
                try:
                    yield connection
                finally:
                    connection.close()
                return
            if any(sidecar_state):
                continue
            before = database.stat()
            shutil.copyfile(database, snapshot)
            after = database.stat()
            stable = (
                before.st_dev,
                before.st_ino,
                before.st_size,
                before.st_mtime_ns,
            ) == (
                after.st_dev,
                after.st_ino,
                after.st_size,
                after.st_mtime_ns,
            )
            if not stable or any(path.exists() for path in sidecars):
                continue

            connection = sqlite3.connect(snapshot, timeout=2)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            try:
                yield connection
            finally:
                connection.close()
            return

    raise sqlite3.OperationalError(
        "encounter ledger changed while opening; rerun the report"
    )


@contextmanager
def _write_transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Serialize a logical state transition while allowing nested helpers."""
    outer_transaction = connection.in_transaction
    if not outer_transaction:
        connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if not outer_transaction:
            connection.rollback()
        raise
    else:
        if not outer_transaction:
            connection.commit()


def skill_revision() -> str:
    override = os.environ.get("SECQUOIA_SKILL_REVISION")
    if override:
        return override
    installed_revision = Path(__file__).with_name(".installed-revision")
    if installed_revision.is_file():
        value = installed_revision.read_text(encoding="utf-8").strip()
        if value:
            return value
    path = Path(__file__).resolve()
    for parent in path.parents:
        if (parent / ".git").exists():
            try:
                result = subprocess.run(
                    ["git", "-C", str(parent), "rev-parse", "HEAD"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                return result.stdout.strip()
            except (OSError, subprocess.SubprocessError):
                break
    return "unknown"


def _workflow_hash(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:24]


def _runtime_label(value: Any) -> str | None:
    """Accept bounded identifier labels, never arbitrary payload text or objects."""
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}", value
    ):
        return None
    if value.lower() in {"unknown", "unspecified", "null"} or value.lower().startswith(
        ("sk-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_")
    ):
        return None
    return value


def _payload_runtime(payload: dict[str, Any]) -> dict[str, str | None]:
    """Read only explicit top-level labels; do not infer from config or transcript."""
    values = {field: _runtime_label(payload.get(field)) for field in RUNTIME_FIELDS}
    # Some hook clients expose the model under model_slug or modelName. Never traverse nested
    # metadata or tool responses, which may contain prompt text and credentials.
    if values["model"] is None:
        values["model"] = _runtime_label(
            payload.get("model_slug") or payload.get("modelName")
        )
    event = payload.get("hook_event_name") or payload.get("hookEventName")
    values["event"] = (
        event
        if isinstance(event, str)
        and event
        in {
            "SessionStart",
            "UserPromptSubmit",
            "PreInvocation",
            "PostInvocation",
            "PreToolUse",
            "PostToolUse",
            "PostToolUseFailure",
            "Stop",
            "SubagentStop",
            "StopFailure",
            "SessionEnd",
        }
        else "unknown"
    )
    return values


def _target_resolution(workflow_id: str, workflow_label: str) -> str:
    """Separate classifier coverage gaps from tracked missing-read checks."""
    components = workflow_id.split(":", 3) if workflow_id.startswith("github:") else []
    host, repo, target = components[1:] if len(components) == 4 else ("", "", "")
    known_node = target.startswith("graphql-node:") or workflow_label.endswith(
        ":graphql-node"
    )
    unresolved = (
        target.startswith(("graphql:", "dynamic:"))
        or host == "unknown-host"
        or any(marker in host for marker in ("$", "`"))
        or repo == "unknown-dynamic-repo"
        or (not known_node and repo == "unknown-repo")
        or workflow_label.endswith(
            (":graphql", ":dynamic API target", ":dynamic target")
        )
        or workflow_label == "dynamic GitHub repository target"
        or (
            not known_node
            and workflow_label.startswith(
                ("unknown-repo:", "unknown-repo#", "unknown-dynamic-repo:")
            )
        )
    )
    return "unresolved_target" if unresolved else "tracked_target"


def _report_resolution_sql(
    connection: sqlite3.Connection, alias: str = "e"
) -> tuple[str, str]:
    # Reporting must also work against a read-only database created by an older
    # runner. Only unmistakable legacy labels identify unsupported target shapes;
    # these are labelled inference, never backfilled as new observations.
    connection.create_function(
        "legacy_target_resolution", 1, lambda label: _target_resolution("", label)
    )
    columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(encounters)")
    }
    inferred = f"legacy_target_resolution({alias}.workflow_label)"
    if "target_resolution" not in columns:
        return inferred, "1"
    return (
        f"CASE WHEN {alias}.target_resolution IN ('tracked_target', 'unresolved_target') "
        f"THEN {alias}.target_resolution ELSE {inferred} END",
        f"({alias}.target_resolution = 'legacy')",
    )


def record_encounter(
    connection: sqlite3.Connection,
    *,
    rule_id: str,
    workflow_id: str,
    workflow_label: str,
    agent: str,
    outcome: str,
    revision: str,
    detail: str = "",
    model: str | None = None,
    reasoning_effort: str | None = None,
    client_version: str | None = None,
    harness_version: str | None = None,
    event: str | None = "manual",
    now: datetime | None = None,
    dedupe_hours: int = DEFAULT_DEDUPE_HOURS,
) -> int:
    if outcome not in OUTCOME_RANK:
        raise ValueError(f"unknown outcome: {outcome}")
    if rule_id not in RULES:
        raise ValueError(f"unknown rule id: {rule_id}")
    current = now or utc_now()
    current_text = isoformat(current)
    cutoff = isoformat(current - timedelta(hours=dedupe_hours))
    workflow_key = _workflow_hash(workflow_id)
    target_resolution = _target_resolution(workflow_id, workflow_label)
    if target_resolution == "unresolved_target":
        detail = (
            "Exact target resolution is unsupported or uncertain. This outcome "
            "records a hook action or unresolved boundary, not a demonstrated "
            "missing-read violation."
        )
    with _write_transaction(connection):
        row = connection.execute(
            """
            SELECT * FROM encounters
            WHERE rule_id = ? AND workflow_key = ? AND last_seen >= ?
            ORDER BY last_seen DESC LIMIT 1
            """,
            (rule_id, workflow_key, cutoff),
        ).fetchone()
        if row is None:
            cursor = connection.execute(
                """
                INSERT INTO encounters (
                    rule_id, workflow_key, workflow_label, first_seen, last_seen,
                    first_agent, last_agent, agents_json, first_skill_revision,
                    last_skill_revision, outcome, attempts, detail, target_resolution
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    rule_id,
                    workflow_key,
                    workflow_label,
                    current_text,
                    current_text,
                    agent,
                    agent,
                    json.dumps([agent]),
                    revision,
                    revision,
                    outcome,
                    detail,
                    target_resolution,
                ),
            )
            identifier = int(cursor.lastrowid)
        else:
            identifier = int(row["id"])
            agents = set(json.loads(row["agents_json"]))
            agents.add(agent)
            strongest = max((row["outcome"], outcome), key=OUTCOME_RANK.__getitem__)
            connection.execute(
                """
                UPDATE encounters
                SET last_seen = ?, last_agent = ?, agents_json = ?,
                    last_skill_revision = ?, outcome = ?, attempts = attempts + 1,
                    detail = CASE WHEN ? = '' THEN detail ELSE ? END
                WHERE id = ?
                """,
                (
                    current_text,
                    agent,
                    json.dumps(sorted(agents)),
                    revision,
                    strongest,
                    detail,
                    detail,
                    row["id"],
                ),
            )
        connection.execute(
            """
            INSERT INTO encounter_observations (
                encounter_id, observed_at, agent, model, reasoning_effort,
                client_version, harness_version, event, skill_revision, outcome, target_resolution
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                identifier,
                current_text,
                agent,
                _runtime_label(model),
                _runtime_label(reasoning_effort),
                _runtime_label(client_version),
                _runtime_label(harness_version),
                _runtime_label(event) or "unknown",
                revision,
                outcome,
                target_resolution,
            ),
        )
        return identifier


_RUNTIME_REPORT_QUERIES: dict[tuple[bool, bool], str] = {
    (True, True): """
        SELECT o.agent, o.model, o.reasoning_effort, o.client_version,
               o.harness_version, o.event, o.skill_revision,
               COUNT(*) AS observations, COUNT(DISTINCT e.id) AS episodes_touched,
               SUM(o.outcome = 'passed' AND (CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END END) = 'tracked_target') AS passed,
               SUM(o.outcome = 'prevented' AND (CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END END) = 'tracked_target') AS prevented,
               SUM(o.outcome = 'escaped' AND (CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END END) = 'tracked_target') AS escaped,
               SUM((CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END END) = 'unresolved_target') AS unresolved_target
        FROM encounter_observations o JOIN encounters e ON e.id = o.encounter_id
        WHERE e.rule_id = ? AND e.last_seen >= ?
        GROUP BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
        ORDER BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
    """,
    (True, False): """
        SELECT o.agent, o.model, o.reasoning_effort, o.client_version,
               o.harness_version, o.event, o.skill_revision,
               COUNT(*) AS observations, COUNT(DISTINCT e.id) AS episodes_touched,
               SUM(o.outcome = 'passed' AND (CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'tracked_target') AS passed,
               SUM(o.outcome = 'prevented' AND (CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'tracked_target') AS prevented,
               SUM(o.outcome = 'escaped' AND (CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'tracked_target') AS escaped,
               SUM((CASE WHEN o.target_resolution IN ('tracked_target', 'unresolved_target') THEN o.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'unresolved_target') AS unresolved_target
        FROM encounter_observations o JOIN encounters e ON e.id = o.encounter_id
        WHERE e.rule_id = ? AND e.last_seen >= ?
        GROUP BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
        ORDER BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
    """,
    (False, True): """
        SELECT o.agent, o.model, o.reasoning_effort, o.client_version,
               o.harness_version, o.event, o.skill_revision,
               COUNT(*) AS observations, COUNT(DISTINCT e.id) AS episodes_touched,
               SUM(o.outcome = 'passed' AND (CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'tracked_target') AS passed,
               SUM(o.outcome = 'prevented' AND (CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'tracked_target') AS prevented,
               SUM(o.outcome = 'escaped' AND (CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'tracked_target') AS escaped,
               SUM((CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target') THEN e.target_resolution ELSE legacy_target_resolution(e.workflow_label) END) = 'unresolved_target') AS unresolved_target
        FROM encounter_observations o JOIN encounters e ON e.id = o.encounter_id
        WHERE e.rule_id = ? AND e.last_seen >= ?
        GROUP BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
        ORDER BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
    """,
    (False, False): """
        SELECT o.agent, o.model, o.reasoning_effort, o.client_version,
               o.harness_version, o.event, o.skill_revision,
               COUNT(*) AS observations, COUNT(DISTINCT e.id) AS episodes_touched,
               SUM(o.outcome = 'passed' AND legacy_target_resolution(e.workflow_label) = 'tracked_target') AS passed,
               SUM(o.outcome = 'prevented' AND legacy_target_resolution(e.workflow_label) = 'tracked_target') AS prevented,
               SUM(o.outcome = 'escaped' AND legacy_target_resolution(e.workflow_label) = 'tracked_target') AS escaped,
               SUM(legacy_target_resolution(e.workflow_label) = 'unresolved_target') AS unresolved_target
        FROM encounter_observations o JOIN encounters e ON e.id = o.encounter_id
        WHERE e.rule_id = ? AND e.last_seen >= ?
        GROUP BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
        ORDER BY o.agent, o.model, o.reasoning_effort, o.client_version,
                 o.harness_version, o.event, o.skill_revision
    """,
}

_REPORT_ENCOUNTERS_QUERIES: dict[bool, str] = {
    True: """
        WITH assessed AS (
            SELECT e.*,
                   (CASE WHEN e.target_resolution IN ('tracked_target', 'unresolved_target')
                         THEN e.target_resolution
                         ELSE legacy_target_resolution(e.workflow_label) END) AS assessment,
                   (e.target_resolution = 'legacy') AS legacy_assessment
            FROM encounters e WHERE last_seen >= ?
        )
        SELECT
            rule_id,
            COUNT(*) AS total_episodes,
            SUM(assessment = 'tracked_target') AS opportunities,
            SUM(assessment = 'tracked_target' AND outcome != 'passed') AS violations,
            SUM(assessment = 'tracked_target' AND outcome = 'prevented') AS prevented,
            SUM(assessment = 'tracked_target' AND outcome = 'escaped') AS escaped,
            SUM(assessment = 'unresolved_target') AS unresolved_target_episodes,
            SUM(legacy_assessment) AS legacy_inferred_target_episodes,
            COUNT(DISTINCT CASE WHEN assessment = 'tracked_target' THEN workflow_key END) AS distinct_targets,
            GROUP_CONCAT(DISTINCT last_skill_revision) AS revisions,
            MIN(first_seen) AS first_seen,
            MAX(last_seen) AS last_seen
        FROM assessed
        GROUP BY rule_id
        HAVING violations >= ? OR unresolved_target_episodes > 0
        ORDER BY violations DESC, rule_id
    """,
    False: """
        WITH assessed AS (
            SELECT e.*,
                   legacy_target_resolution(e.workflow_label) AS assessment,
                   1 AS legacy_assessment
            FROM encounters e WHERE last_seen >= ?
        )
        SELECT
            rule_id,
            COUNT(*) AS total_episodes,
            SUM(assessment = 'tracked_target') AS opportunities,
            SUM(assessment = 'tracked_target' AND outcome != 'passed') AS violations,
            SUM(assessment = 'tracked_target' AND outcome = 'prevented') AS prevented,
            SUM(assessment = 'tracked_target' AND outcome = 'escaped') AS escaped,
            SUM(assessment = 'unresolved_target') AS unresolved_target_episodes,
            SUM(legacy_assessment) AS legacy_inferred_target_episodes,
            COUNT(DISTINCT CASE WHEN assessment = 'tracked_target' THEN workflow_key END) AS distinct_targets,
            GROUP_CONCAT(DISTINCT last_skill_revision) AS revisions,
            MIN(first_seen) AS first_seen,
            MAX(last_seen) AS last_seen
        FROM assessed
        GROUP BY rule_id
        HAVING violations >= ? OR unresolved_target_episodes > 0
        ORDER BY violations DESC, rule_id
    """,
}


def _runtime_report(
    connection: sqlite3.Connection, rule_id: str, cutoff: str
) -> dict[str, Any]:
    """Report event cohorts, preserving uncertainty for legacy/mixed-version rows."""
    attempts = connection.execute(
        "SELECT COALESCE(SUM(attempts), 0) FROM encounters WHERE rule_id = ? AND last_seen >= ?",
        (rule_id, cutoff),
    ).fetchone()[0]
    exists = connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'encounter_observations'"
    ).fetchone()
    cohorts = []
    _report_resolution_sql(connection)
    if exists:
        obs_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(encounter_observations)")
        }
        enc_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(encounters)")
        }
        query = _RUNTIME_REPORT_QUERIES[
            ("target_resolution" in obs_columns, "target_resolution" in enc_columns)
        ]
        cohorts = [
            dict(row)
            for row in connection.execute(query, (rule_id, cutoff)).fetchall()
        ]
    recorded = sum(row["observations"] for row in cohorts)
    return {
        "runtime_observations": cohorts,
        "recorded_observations": recorded,
        "unattributed_legacy_observations": max(0, attempts - recorded),
        "attribution_note": (
            "Runtime labels describe observed events, not causal model attribution. "
            "Cohorts can share episodes; counts include all observations of episodes "
            "active in the report window. Historical attempts without observation "
            "rows have unknown runtime and per-attempt outcome. Unresolved target "
            "observations are classifier coverage gaps and excluded from passed, "
            "prevented, and escaped behavior counts."
        ),
    }


def report_remote_write_observations(
    connection: sqlite3.Connection | None,
    *,
    since_days: int = DEFAULT_REPORT_DAYS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Report audit attempts separately, including read-only legacy databases."""
    observations = []
    if connection is not None and connection.execute(
        "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'remote_write_observations'"
    ).fetchone():
        cutoff = isoformat((now or utc_now()) - timedelta(days=since_days))
        for row in connection.execute(
            """
            SELECT agent, reported_role, role_source, operation, skill_revision,
                runtime_json, COUNT(*) AS attempts,
                MIN(observed_at) AS first_seen, MAX(observed_at) AS last_seen
            FROM remote_write_observations WHERE observed_at >= ?
            GROUP BY agent, reported_role, role_source, operation, skill_revision, runtime_json
            ORDER BY agent, reported_role, operation, skill_revision, runtime_json
            """,
            (cutoff,),
        ).fetchall():
            observation = dict(row)
            observation["runtime"] = json.loads(observation.pop("runtime_json"))
            observations.append(observation)
    return {
        "authorization_assessed": False,
        "coverage_note": (
            "Audit only: recognized PreToolUse attempts, not completed writes or "
            "authorization violations. Worker publication may be explicitly authorized. "
            "Claude agent_id is reported worker metadata, not verified authority; "
            "other clients and missing metadata have unknown role. Literal git pushes "
            "and existing gh classifier coverage only; scripts, aliases, dynamic git "
            "arguments, heredoc body expansions, unobserved tool channels and "
            "unsupported forms are not covered. Audit preprocessing excludes comments "
            "and simple heredoc data; unsupported heredoc syntax skips recognition. "
            "No observations does not establish absence of writes. Attempts with a tool "
            "ID deduplicate per session/agent/operation; missing IDs cannot deduplicate. "
            f"Observations retained for {HOOK_STATE_RETENTION_DAYS} days; they never "
            "contribute to lesson eligibility or change hook decisions."
        ),
        "observations": observations,
    }


def report_encounters(
    connection: sqlite3.Connection,
    *,
    since_days: int = DEFAULT_REPORT_DAYS,
    min_encounters: int = DEFAULT_MIN_ENCOUNTERS,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    cutoff = isoformat((now or utc_now()) - timedelta(days=since_days))
    agents_by_rule: dict[str, set[str]] = {}
    for agent_row in connection.execute(
        "SELECT rule_id, agents_json FROM encounters WHERE last_seen >= ?", (cutoff,)
    ).fetchall():
        try:
            agents = json.loads(agent_row["agents_json"])
        except (TypeError, json.JSONDecodeError):
            agents = []
        if isinstance(agents, list):
            agents_by_rule.setdefault(agent_row["rule_id"], set()).update(
                str(agent) for agent in agents if agent
            )
    _report_resolution_sql(connection)
    enc_columns = {
        row["name"] for row in connection.execute("PRAGMA table_info(encounters)")
    }
    query = _REPORT_ENCOUNTERS_QUERIES["target_resolution" in enc_columns]
    rows = connection.execute(query, (cutoff, min_encounters)).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        rule = RULES[row["rule_id"]]
        result.append(
            {
                "rule_id": row["rule_id"],
                "skill": rule["skill"],
                "severity": rule["severity"],
                "description": rule["description"],
                "opportunities": row["opportunities"],
                "total_episodes": row["total_episodes"],
                "unresolved_target_episodes": row["unresolved_target_episodes"],
                "legacy_inferred_target_episodes": row[
                    "legacy_inferred_target_episodes"
                ],
                "eligible_for_lessons": row["violations"] >= min_encounters,
                "target_resolution_note": (
                    "Unresolved targets are coverage diagnostics, excluded from "
                    "violation/opportunity counts and the lessons threshold. "
                    "Conservative enforcement may still deny unsupported shapes. "
                    "Legacy target assessments are inferred from labels; other "
                    "historical checks have not been revalidated."
                ),
                "violations": row["violations"],
                "prevented": row["prevented"],
                "escaped": row["escaped"],
                "distinct_targets": row["distinct_targets"],
                "agents": sorted(agents_by_rule.get(row["rule_id"], set())),
                "revisions": sorted(filter(None, (row["revisions"] or "").split(","))),
                "first_seen": row["first_seen"],
                "last_seen": row["last_seen"],
                **_runtime_report(connection, row["rule_id"], cutoff),
            }
        )
    return result


def _normalize_repo(value: str) -> str:
    value = value.strip().removesuffix(".git")
    user, sep, host_path = value.partition("@")
    if sep and user == "git" and host_path.startswith("github.com:"):
        return host_path.split(":", 1)[1]
    match = re.search(r"github\.com[/:]([^/]+/[^/]+)$", value)
    if match:
        return match.group(1)
    return value or "unknown-repo"


def _repo_from_cwd(cwd: str | None) -> str:
    if cwd is None:
        return "unknown-repo"
    try:
        result = subprocess.run(
            ["git", "-C", cwd, "config", "--get", "remote.origin.url"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
        return _normalize_repo(result.stdout)
    except (OSError, subprocess.SubprocessError):
        return "unknown-repo"


_CD_OPTION_TOKENS = frozenset({"-L", "-P", "-e", "-@"})


def _cd_segment_directory(
    segment: list[str], current: str | None
) -> tuple[bool, str | None]:
    """Interpret a shell segment as a cd builtin invocation.

    Returns (is_cd, new_directory). new_directory is None when the
    destination cannot be resolved statically: a dynamic value, cd -, no
    argument, extra arguments, or a relative path from an unknown directory."""
    if not segment or segment[0] != "cd":
        return False, None
    args = list(segment[1:])
    while args and args[0] in _CD_OPTION_TOKENS:
        args.pop(0)
    if args and args[0] == "--":
        args.pop(0)
    if len(args) != 1:
        return True, None
    target = args[0]
    if target == "-" or _dynamic_shell_value(target):
        return True, None
    if target.startswith("~"):
        target = os.path.expanduser(target)
    if os.path.isabs(target):
        return True, os.path.normpath(target)
    if current is None:
        return True, None
    return True, os.path.normpath(os.path.join(current, target))


def _tokenize_shell(command: str) -> list[str]:
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|\n")
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        try:
            return shlex.split(command.replace("\n", ";"), posix=False)
        except ValueError:
            return [word.value for word in _tokenize_shell_words(command)]


def _gh_token(token: str) -> str | None:
    return "gh" if Path(token).name == "gh" else None


def _command_substitutions(command: str) -> Iterable[str]:
    """Yield executable command substitutions, excluding single-quoted text."""
    index = 0
    quote = ""
    while index < len(command):
        char = command[index]
        if char == "\\":
            index += 2
            continue
        if quote == "'":
            if char == "'":
                quote = ""
            index += 1
            continue
        if char == "'" and not quote:
            quote = "'"
            index += 1
            continue
        if char == '"':
            quote = "" if quote == '"' else ('"' if not quote else quote)
            index += 1
            continue
        if char == "`":
            end = index + 1
            while end < len(command):
                if command[end] == "\\":
                    end += 2
                    continue
                if command[end] == "`":
                    yield command[index + 1 : end]
                    index = end + 1
                    break
                end += 1
            else:
                return
            continue
        prefixed_parenthesis = (
            char in "$<>"
            and index + 1 < len(command)
            and command[index + 1] == "("
            and (char == "$" or not quote)
        )
        grouped_parenthesis = (
            char == "("
            and not quote
            and (index == 0 or command[index - 1] not in "$<>")
        )
        if prefixed_parenthesis or grouped_parenthesis:
            start = index + (2 if prefixed_parenthesis else 1)
            end = start
            depth = 1
            inner_quote = ""
            while end < len(command):
                inner = command[end]
                if inner == "\\":
                    end += 2
                    continue
                if inner_quote == "'":
                    if inner == "'":
                        inner_quote = ""
                    end += 1
                    continue
                if inner == "'" and not inner_quote:
                    inner_quote = "'"
                elif inner == '"':
                    inner_quote = (
                        ""
                        if inner_quote == '"'
                        else ('"' if not inner_quote else inner_quote)
                    )
                elif not inner_quote and inner == "(":
                    depth += 1
                elif not inner_quote and inner == ")":
                    depth -= 1
                    if depth == 0:
                        yield command[start:end]
                        index = end + 1
                        break
                end += 1
            else:
                return
            continue
        index += 1


@dataclass(frozen=True)
class _ExecWrapperGrammar:
    value_options: frozenset[str] = frozenset()
    boolean_options: frozenset[str] = frozenset()
    optional_inline_value_options: frozenset[str] = frozenset()
    terminal_options: frozenset[str] = frozenset()
    nonexecuting_options: frozenset[str] = frozenset()
    wait_options: frozenset[str] = frozenset()
    detaching_options: frozenset[str] = frozenset()
    scope_options: frozenset[str] = frozenset()
    cwd_value_options: frozenset[str] = frozenset()
    unknown_cwd_options: frozenset[str] = frozenset()
    required_any_options: frozenset[str] = frozenset()
    preserve_environment_options: frozenset[str] = frozenset()
    positional_operands: int = 0
    numeric_adjustment: bool = False
    short_option_clusters: bool = False
    command_environment: bool = False
    scrubs_environment: bool = False


@dataclass(frozen=True)
class _WrapperConsumption:
    span: int
    read_success_coupled: bool
    repository_scope_changed: bool = False
    working_directory_changed: bool = False
    working_directory: str | None = None
    command_environment: dict[str, str] | None = None
    scrubs_environment: bool = False
    preserve_all_environment: bool = False
    preserved_environment: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _EnvConsumption:
    span: int
    environment: dict[str, str]
    unset_variables: frozenset[str]
    clear_environment: bool
    repository_scope_changed: bool
    working_directory: str | None
    split_command: str | None = None


@dataclass(frozen=True)
class _ExecutionContext:
    environment: dict[str, str]
    read_success_coupled: bool = True
    repository_scope_changed: bool = False
    host_environment_reset: bool = False
    host_environment_uncertain: bool = False
    working_directory: str | None = None


# Token sentinels represent repository scope or hostname that a wrapper makes
# unknowable. Their leading "$" routes them through _dynamic_shell_value, so an
# operation carrying one can never be read-eligible or exact-scope evidence.
# The text is stable on purpose: identically wrapped retries normalize to the
# same workflow key and dedupe into one episode. Verification stays fail-closed —
# no eligible read can ever share a sentinel key, so a host- or scope-scrubbed
# write keeps its readback obligation until the turn escapes, unless the write
# is rerun without environment scrubbing so its scope remains verifiable.
# Unknown working directories remain None instead of becoming a filesystem
# path: relative @file inputs then fail closed without touching the filesystem.
WRAPPER_UNKNOWN_HOST_SENTINEL = "$SECQUOIA_WRAPPER_UNKNOWN_HOST"
WRAPPER_CWD_SENTINEL = "$SECQUOIA_WRAPPER_CWD"

# These wrappers execute a following command, but only when their option grammar
# is known. Unknown options fail closed: guessing whether they consume a value
# can otherwise hide the real command or expose inert argument text as "gh".
# Launchers outside these tables — such as find -exec, parallel, script -c,
# ssh, or su -c — are deliberately out of scope: their prefixes never parse as
# executable, so nothing behind them can authorize a write, and gh writes behind
# them stay untracked — the README's "workflow guard, not a security sandbox"
# boundary. Extend a grammar rather than loosening the parser when a new wrapper
# matters.
EXEC_THROUGH_WRAPPERS = {
    "ionice": _ExecWrapperGrammar(
        value_options=frozenset({"-c", "-n", "--class", "--classdata"}),
        boolean_options=frozenset({"-t", "--ignore"}),
        terminal_options=frozenset({"-h", "-V", "--help", "--version"}),
        nonexecuting_options=frozenset({"-p", "-P", "-u", "--pid", "--pgid", "--uid"}),
    ),
    "nice": _ExecWrapperGrammar(
        value_options=frozenset({"-n", "--adjustment"}),
        terminal_options=frozenset({"--help", "--version"}),
        numeric_adjustment=True,
    ),
    "nohup": _ExecWrapperGrammar(terminal_options=frozenset({"--help", "--version"})),
    "setsid": _ExecWrapperGrammar(
        boolean_options=frozenset({"-c", "-f", "-w", "--ctty", "--fork", "--wait"}),
        terminal_options=frozenset({"-h", "-V", "--help", "--version"}),
        wait_options=frozenset({"-w", "--wait"}),
        short_option_clusters=True,
    ),
    "stdbuf": _ExecWrapperGrammar(
        value_options=frozenset({"-e", "-i", "-o", "--error", "--input", "--output"}),
        terminal_options=frozenset({"--help", "--version"}),
        required_any_options=frozenset(
            {"-e", "-i", "-o", "--error", "--input", "--output"}
        ),
    ),
    "sudo": _ExecWrapperGrammar(
        value_options=frozenset(
            {
                "-C",
                "-D",
                "-R",
                "-T",
                "-U",
                "-a",
                "-c",
                "-g",
                "-h",
                "-p",
                "-r",
                "-t",
                "-u",
                "--auth-type",
                "--chdir",
                "--chroot",
                "--close-from",
                "--command-timeout",
                "--group",
                "--host",
                "--login-class",
                "--other-user",
                "--prompt",
                "--role",
                "--type",
                "--user",
            }
        ),
        boolean_options=frozenset(
            {
                "-A",
                "-B",
                "-E",
                "-H",
                "-P",
                "-S",
                "-b",
                "-i",
                "-k",
                "-n",
                "-s",
                "--askpass",
                "--background",
                "--bell",
                "--login",
                "--non-interactive",
                "--preserve-groups",
                "--reset-timestamp",
                "--set-home",
                "--shell",
                "--stdin",
            }
        ),
        detaching_options=frozenset({"-b", "--background"}),
        scope_options=frozenset({"-D", "-R", "-i", "--chdir", "--chroot", "--login"}),
        cwd_value_options=frozenset({"-D", "--chdir"}),
        unknown_cwd_options=frozenset({"-R", "-i", "--chroot", "--login"}),
        optional_inline_value_options=frozenset({"--preserve-env"}),
        preserve_environment_options=frozenset({"-E", "--preserve-env"}),
        short_option_clusters=True,
        command_environment=True,
        scrubs_environment=True,
        terminal_options=frozenset(
            {
                "-K",
                "-V",
                "-e",
                "-l",
                "-v",
                "--edit",
                "--help",
                "--list",
                "--remove-timestamp",
                "--validate",
                "--version",
            }
        ),
    ),
    "timeout": _ExecWrapperGrammar(
        value_options=frozenset({"-k", "-s", "--kill-after", "--signal"}),
        boolean_options=frozenset(
            {"-v", "--foreground", "--preserve-status", "--verbose"}
        ),
        terminal_options=frozenset({"--help", "--version"}),
        positional_operands=1,
    ),
}

# xargs appends stdin-derived arguments, so a direct "xargs gh ..." command is
# incomplete and stays untracked, whereas a shell-wrapped "xargs bash -c 'gh ...'"
# carries its full gh command inline and is scanned.
SHELL_ONLY_EXEC_WRAPPERS = {
    "xargs": _ExecWrapperGrammar(
        value_options=frozenset(
            {
                "-E",
                "-I",
                "-L",
                "-P",
                "-a",
                "-d",
                "-n",
                "-s",
                "--arg-file",
                "--delimiter",
                "--max-args",
                "--max-chars",
                "--max-procs",
                "--process-slot-var",
            }
        ),
        boolean_options=frozenset(
            {
                "-0",
                "-o",
                "-p",
                "-r",
                "-t",
                "-x",
                "--exit",
                "--interactive",
                "--no-run-if-empty",
                "--null",
                "--open-tty",
                "--show-limits",
                "--verbose",
            }
        ),
        optional_inline_value_options=frozenset(
            {"-e", "-i", "-l", "--eof", "--max-lines", "--replace"}
        ),
        terminal_options=frozenset({"--help", "--version"}),
        short_option_clusters=True,
    ),
}


def _attached_option(token: str, options: frozenset[str]) -> str | None:
    for option in options:
        if option.startswith("--") and token.startswith(f"{option}="):
            return option
        if len(option) == 2 and token.startswith(option) and token != option:
            return option
    return None


def _attached_option_argument(token: str, option: str) -> str:
    if option.startswith("--"):
        return token.split("=", 1)[1]
    return token[len(option) :].removeprefix("=")


def _wrapper_value_is_valid(wrapper: str, option: str, value: str) -> bool:
    if not value:
        return False
    if wrapper == "nice" and option in {"-n", "--adjustment"}:
        return re.fullmatch(r"[+-]?\d+", value) is not None
    if wrapper == "timeout" and option in {
        "duration",
        "-k",
        "--kill-after",
    }:
        return (
            re.fullmatch(
                r"[+]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?|inf(?:inity)?)"
                r"(?:[smhd])?",
                value,
                re.I,
            )
            is not None
        )
    if wrapper == "stdbuf" and option in {
        "-e",
        "-i",
        "-o",
        "--error",
        "--input",
        "--output",
    }:
        if value == "L":
            return option not in {"-i", "--input"}
        return (
            re.fullmatch(r"\d+(?:[kKmMgGtTpPeEzZyYrRqQ](?:i?B)?)?", value) is not None
        )
    if wrapper == "xargs" and option in {
        "-L",
        "-P",
        "-l",
        "-n",
        "-s",
        "--max-args",
        "--max-chars",
        "--max-lines",
        "--max-procs",
    }:
        if re.fullmatch(r"\d+", value) is None:
            return False
        if option in {"-P", "--max-procs"}:
            return True
        return int(value) > 0
    return True


def _consume_short_option_cluster(
    token: str,
    tokens: list[str],
    index: int,
    wrapper: str,
    grammar: _ExecWrapperGrammar,
) -> tuple[int, set[str], dict[str, str]] | None:
    if (
        not grammar.short_option_clusters
        or not token.startswith("-")
        or token.startswith("--")
        or len(token) < 3
    ):
        return None
    seen: set[str] = set()
    values: dict[str, str] = {}
    offset = 1
    while offset < len(token):
        option = f"-{token[offset]}"
        if option in grammar.boolean_options:
            seen.add(option)
            offset += 1
            continue
        if option in grammar.value_options:
            value = token[offset + 1 :]
            next_index = index + 1
            if not value:
                if next_index >= len(tokens):
                    return None
                value = tokens[next_index]
                next_index += 1
            if not _wrapper_value_is_valid(wrapper, option, value):
                return None
            seen.add(option)
            values[option] = value
            return next_index, seen, values
        if option in grammar.optional_inline_value_options:
            seen.add(option)
            value = token[offset + 1 :]
            if value:
                if not _wrapper_value_is_valid(wrapper, option, value):
                    return None
                values[option] = value
            return index + 1, seen, values
        return None
    return index + 1, seen, values


def _consume_exec_wrapper(
    tokens: list[str], grammars: dict[str, _ExecWrapperGrammar]
) -> _WrapperConsumption | None:
    """Parse one wrapper prefix without borrowing the following command token."""
    wrapper = Path(tokens[0]).name
    grammar = grammars.get(wrapper)
    if grammar is None:
        return None
    pending_operands = grammar.positional_operands
    seen_options: set[str] = set()
    option_values: dict[str, str] = {}
    command_environment: dict[str, str] = {}
    positional_index = 0
    index = 1
    options_done = False
    while index < len(tokens):
        token = tokens[index]
        if not options_done and token == "--":
            options_done = True
            index += 1
            continue
        if not options_done and token.startswith("-") and token != "-":
            if token in grammar.terminal_options:
                return None
            if token in grammar.nonexecuting_options or _attached_option(
                token, grammar.nonexecuting_options
            ):
                return None
            if token in grammar.value_options:
                if index + 1 >= len(tokens):
                    return None
                value = tokens[index + 1]
                if not _wrapper_value_is_valid(wrapper, token, value):
                    return None
                seen_options.add(token)
                option_values[token] = value
                index += 2
                continue
            attached_value = _attached_option(token, grammar.value_options)
            if attached_value:
                value = _attached_option_argument(token, attached_value)
                if not _wrapper_value_is_valid(wrapper, attached_value, value):
                    return None
                seen_options.add(attached_value)
                option_values[attached_value] = value
                index += 1
                continue
            if token in grammar.optional_inline_value_options:
                seen_options.add(token)
                index += 1
                continue
            attached_optional = _attached_option(
                token, grammar.optional_inline_value_options
            )
            if attached_optional:
                value = _attached_option_argument(token, attached_optional)
                if not _wrapper_value_is_valid(wrapper, attached_optional, value):
                    return None
                seen_options.add(attached_optional)
                option_values[attached_optional] = value
                index += 1
                continue
            if token in grammar.boolean_options:
                seen_options.add(token)
                index += 1
                continue
            cluster = _consume_short_option_cluster(
                token, tokens, index, wrapper, grammar
            )
            if cluster is not None:
                index, cluster_seen, cluster_values = cluster
                seen_options.update(cluster_seen)
                option_values.update(cluster_values)
                continue
            if grammar.numeric_adjustment and re.fullmatch(r"-\d+", token):
                index += 1
                continue
            return None
        if not options_done and grammar.command_environment:
            match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", token, re.S)
            if match:
                command_environment[match.group(1)] = match.group(2)
                index += 1
                continue
        if pending_operands:
            option = (
                "duration" if wrapper == "timeout" and positional_index == 0 else ""
            )
            if option and not _wrapper_value_is_valid(wrapper, option, token):
                return None
            pending_operands -= 1
            positional_index += 1
            index += 1
            continue
        break
    if pending_operands or (
        grammar.required_any_options
        and not grammar.required_any_options.intersection(seen_options)
    ):
        return None
    working_directory_changed = bool(grammar.scope_options.intersection(seen_options))
    working_directory = None
    if not grammar.unknown_cwd_options.intersection(seen_options):
        for option in grammar.cwd_value_options:
            if option in option_values:
                working_directory = option_values[option]
                break
    preserve_all_environment = bool(
        "-E" in seen_options
        or ("--preserve-env" in seen_options and "--preserve-env" not in option_values)
    )
    preserved_environment: set[str] = set()
    preserve_value = option_values.get("--preserve-env")
    if preserve_value:
        preserved_environment.update(
            name.strip() for name in preserve_value.split(",") if name.strip()
        )
    if {"-i", "--login"}.intersection(seen_options):
        preserve_all_environment = False
        preserved_environment.clear()
    return _WrapperConsumption(
        span=index,
        read_success_coupled=(
            (
                not grammar.wait_options
                or bool(grammar.wait_options.intersection(seen_options))
            )
            and not grammar.detaching_options.intersection(seen_options)
        ),
        repository_scope_changed=working_directory_changed,
        working_directory_changed=working_directory_changed,
        working_directory=working_directory,
        command_environment=command_environment,
        scrubs_environment=grammar.scrubs_environment,
        preserve_all_environment=preserve_all_environment,
        preserved_environment=frozenset(preserved_environment),
    )


ENV_VALUE_OPTIONS = frozenset({"-C", "-u", "--chdir", "--unset"})
ENV_OPTIONAL_INLINE_VALUE_OPTIONS = frozenset(
    {"--block-signal", "--default-signal", "--ignore-signal"}
)
ENV_SPLIT_OPTIONS = frozenset({"-S", "--split-string"})
ENV_BOOLEAN_OPTIONS = frozenset(
    {
        "-i",
        "-v",
        "--debug",
        "--ignore-environment",
        "--list-signal-handling",
    }
)
ENV_TERMINAL_OPTIONS = frozenset({"-0", "--help", "--null", "--version"})


def _consume_env_wrapper(tokens: list[str]) -> _EnvConsumption | None:
    if not tokens or Path(tokens[0]).name != "env":
        return None
    environment: dict[str, str] = {}
    unset_variables: set[str] = set()
    clear_environment = False
    repository_scope_changed = False
    working_directory = None
    split_command = None
    index = 1
    options_done = False
    while index < len(tokens):
        token = tokens[index]
        if not options_done and token == "-":
            clear_environment = True
            index += 1
            continue
        if not options_done and token == "--":
            options_done = True
            index += 1
            continue
        if not options_done and token.startswith("-") and token != "-":
            if token in ENV_TERMINAL_OPTIONS:
                return None
            if token in ENV_SPLIT_OPTIONS:
                if index + 1 >= len(tokens):
                    return None
                split_command = tokens[index + 1]
                index += 2
                break
            attached_split = _attached_option(token, ENV_SPLIT_OPTIONS)
            if attached_split:
                split_command = _attached_option_argument(token, attached_split)
                index += 1
                break
            if token in ENV_VALUE_OPTIONS:
                if index + 1 >= len(tokens):
                    return None
                value = tokens[index + 1]
                if token in {"-u", "--unset"}:
                    unset_variables.add(value)
                else:
                    repository_scope_changed = True
                    working_directory = value
                index += 2
                continue
            attached_value = _attached_option(token, ENV_VALUE_OPTIONS)
            if attached_value:
                value = _attached_option_argument(token, attached_value)
                if attached_value in {"-u", "--unset"}:
                    unset_variables.add(value)
                else:
                    repository_scope_changed = True
                    working_directory = value
                index += 1
                continue
            if token in ENV_OPTIONAL_INLINE_VALUE_OPTIONS or _attached_option(
                token, ENV_OPTIONAL_INLINE_VALUE_OPTIONS
            ):
                index += 1
                continue
            if token in ENV_BOOLEAN_OPTIONS:
                if token in {"-i", "--ignore-environment"}:
                    clear_environment = True
                index += 1
                continue
            if token.startswith("-") and not token.startswith("--") and len(token) > 2:
                offset = 1
                cluster_valid = True
                while offset < len(token):
                    option = f"-{token[offset]}"
                    if option == "-0":
                        return None
                    if option in {"-i", "-v"}:
                        if option == "-i":
                            clear_environment = True
                        offset += 1
                        continue
                    if option in {"-C", "-S", "-u"}:
                        value = token[offset + 1 :]
                        next_index = index + 1
                        if not value:
                            if next_index >= len(tokens):
                                return None
                            value = tokens[next_index]
                            next_index += 1
                        if option == "-u":
                            unset_variables.add(value)
                        elif option == "-C":
                            repository_scope_changed = True
                            working_directory = value
                        else:
                            split_command = value
                        index = next_index
                        break
                    cluster_valid = False
                    break
                if not cluster_valid:
                    return None
                if offset >= len(token):
                    index += 1
                if split_command is not None:
                    break
                continue
            return None
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", token, re.S)
        if not match:
            break
        environment[match.group(1)] = match.group(2)
        index += 1
    return _EnvConsumption(
        span=index,
        environment=environment,
        unset_variables=frozenset(unset_variables),
        clear_environment=clear_environment,
        repository_scope_changed=repository_scope_changed,
        working_directory=working_directory,
        split_command=split_command,
    )


def _resolved_working_directory(current: str | None, value: str | None) -> str | None:
    if not value or _dynamic_shell_value(value):
        return None
    if os.path.isabs(value):
        return os.path.normpath(value)
    if current is None:
        return None
    return os.path.normpath(os.path.join(current, value))


def _apply_env_consumption(
    context: _ExecutionContext, consumption: _EnvConsumption
) -> _ExecutionContext:
    environment = dict(context.environment)
    host_environment_reset = context.host_environment_reset
    host_environment_uncertain = context.host_environment_uncertain
    if consumption.clear_environment:
        environment.clear()
        host_environment_reset = True
        host_environment_uncertain = False
    for name in consumption.unset_variables:
        environment.pop(name, None)
        if name == "GH_HOST":
            host_environment_reset = True
            host_environment_uncertain = False
    environment.update(consumption.environment)
    working_directory = context.working_directory
    if consumption.repository_scope_changed:
        working_directory = _resolved_working_directory(
            working_directory, consumption.working_directory
        )
    return _ExecutionContext(
        environment=environment,
        read_success_coupled=context.read_success_coupled,
        repository_scope_changed=(
            context.repository_scope_changed or consumption.repository_scope_changed
        ),
        host_environment_reset=host_environment_reset,
        host_environment_uncertain=host_environment_uncertain,
        working_directory=working_directory,
    )


def _apply_wrapper_consumption(
    context: _ExecutionContext, consumption: _WrapperConsumption
) -> _ExecutionContext:
    environment = dict(context.environment)
    repository_scope_changed = context.repository_scope_changed
    host_environment_reset = context.host_environment_reset
    host_environment_uncertain = context.host_environment_uncertain
    if consumption.scrubs_environment and not consumption.preserve_all_environment:
        preserved = consumption.preserved_environment
        if "GH_REPO" in environment and "GH_REPO" not in preserved:
            environment.pop("GH_REPO", None)
            repository_scope_changed = True
        if "GH_HOST" in environment and "GH_HOST" not in preserved:
            environment.pop("GH_HOST", None)
            host_environment_reset = False
            host_environment_uncertain = True
        environment = {
            name: value for name, value in environment.items() if name in preserved
        }
    command_environment = consumption.command_environment or {}
    environment.update(command_environment)
    if "GH_HOST" in command_environment:
        host_environment_uncertain = False
    working_directory = context.working_directory
    if consumption.working_directory_changed:
        working_directory = _resolved_working_directory(
            working_directory, consumption.working_directory
        )
    return _ExecutionContext(
        environment=environment,
        read_success_coupled=(
            context.read_success_coupled and consumption.read_success_coupled
        ),
        repository_scope_changed=(
            repository_scope_changed or consumption.repository_scope_changed
        ),
        host_environment_reset=host_environment_reset,
        host_environment_uncertain=host_environment_uncertain,
        working_directory=working_directory,
    )


def _inline_environment(
    prefix: list[str], initial: _ExecutionContext | None = None
) -> _ExecutionContext | None:
    remaining = list(prefix)
    context = initial or _ExecutionContext(environment={})
    environment = dict(context.environment)
    index = 0
    while index < len(remaining):
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", remaining[index], re.S)
        if not match:
            break
        environment[match.group(1)] = match.group(2)
        index += 1
    context = _ExecutionContext(
        environment=environment,
        read_success_coupled=context.read_success_coupled,
        repository_scope_changed=context.repository_scope_changed,
        host_environment_reset=context.host_environment_reset,
        host_environment_uncertain=context.host_environment_uncertain,
        working_directory=context.working_directory,
    )
    if index < len(remaining) and remaining[index] in {"command", "exec"}:
        index += 1
    while index < len(remaining):
        token = remaining[index]
        if Path(token).name == "env":
            env_consumption = _consume_env_wrapper(remaining[index:])
            if env_consumption is None or env_consumption.split_command is not None:
                return None
            context = _apply_env_consumption(context, env_consumption)
            index += env_consumption.span
            continue
        consumed = _consume_exec_wrapper(remaining[index:], EXEC_THROUGH_WRAPPERS)
        if consumed is None:
            return None
        context = _apply_wrapper_consumption(context, consumed)
        index += consumed.span
    return context


@dataclass(frozen=True)
class _ShellWord:
    value: str
    unquoted: bool
    command_boundary: bool = False
    assignment: bool = False
    literal: bool = False


class _LiteralShellToken(str):
    """A shell word whose value contains no executable interpolation."""


def _tokenize_shell_words(command: str) -> list[_ShellWord]:
    """Tokenize enough shell grammar to retain reserved-word quote context."""
    words: list[_ShellWord] = []
    value: list[str] = []
    character_unquoted: list[bool] = []
    active = False
    entirely_unquoted = True
    quoted_before_equals = False
    saw_equals = False
    literal = True
    quote = ""
    case_modes: list[str] = []
    at_command_start = True

    def observe_word(word: _ShellWord) -> None:
        nonlocal at_command_start
        if case_modes and word.unquoted and word.value == "esac":
            case_modes.pop()
            at_command_start = False
            return
        if case_modes and case_modes[-1] == "seek-in":
            if word.unquoted and word.value == "in":
                case_modes[-1] = "pattern"
            return
        if case_modes and case_modes[-1] == "pattern":
            return
        if not at_command_start:
            return
        if word.assignment:
            return
        if word.unquoted and word.value == "case":
            case_modes.append("seek-in")
            at_command_start = False
            return
        command_prefixes = {
            "!",
            "do",
            "elif",
            "else",
            "if",
            "then",
            "time",
            "until",
            "while",
            "{",
        }
        if word.unquoted and word.value in command_prefixes:
            return
        at_command_start = False

    def flush() -> None:
        nonlocal active, entirely_unquoted, quoted_before_equals, saw_equals, literal
        if active:
            text = "".join(value)
            equals = text.find("=")
            assignment = (
                equals > 0
                and character_unquoted[equals]
                and not quoted_before_equals
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text[:equals]) is not None
            )
            word = _ShellWord(
                text,
                entirely_unquoted,
                assignment=assignment,
                literal=literal and not quote,
            )
            words.append(word)
            observe_word(word)
        value.clear()
        character_unquoted.clear()
        active = False
        entirely_unquoted = True
        quoted_before_equals = False
        saw_equals = False
        literal = True

    def append_character(char: str, *, unquoted: bool) -> None:
        nonlocal active, entirely_unquoted, quoted_before_equals, saw_equals
        if not saw_equals and not unquoted:
            quoted_before_equals = True
        value.append(char)
        character_unquoted.append(unquoted)
        active = True
        if not unquoted:
            entirely_unquoted = False
        if char == "=" and not saw_equals:
            saw_equals = True

    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            if char == quote:
                quote = ""
                index += 1
                continue
            if quote == '"' and char == "\\" and index + 1 < len(command):
                index += 1
                char = command[index]
            elif quote == '"' and char in "$`":
                literal = False
            append_character(char, unquoted=False)
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
            active = True
            entirely_unquoted = False
            if not saw_equals:
                quoted_before_equals = True
            index += 1
            continue
        if char == "\\" and index + 1 < len(command):
            if command[index + 1] == "\n":
                index += 2
                continue
            index += 1
            append_character(command[index], unquoted=False)
            index += 1
            continue
        if char in " \t\r":
            flush()
            index += 1
            continue
        if char == "\n":
            flush()
            words.append(_ShellWord("\n", True, True))
            at_command_start = True
            index += 1
            continue
        if case_modes and case_modes[-1] == "pattern" and char == ")":
            flush()
            words.append(_ShellWord(")", True, True))
            case_modes[-1] = "command"
            at_command_start = True
            index += 1
            continue
        if case_modes and case_modes[-1] == "pattern" and char == "|":
            append_character(char, unquoted=True)
            index += 1
            continue
        if char in ";&|":
            flush()
            end = index + 1
            while end < len(command) and command[end] in ";&|":
                end += 1
            punctuation = command[index:end]
            words.append(_ShellWord(punctuation, True, True))
            if (
                case_modes
                and case_modes[-1] == "command"
                and punctuation in {";;", ";&", ";;&"}
            ):
                case_modes[-1] = "pattern"
            at_command_start = True
            index = end
            continue
        if char in "$`":
            literal = False
        append_character(char, unquoted=True)
        index += 1
    flush()
    return words


def _shell_command_argument(tokens: list[str], shell_index: int) -> str | None:
    """Return the command following an effective shell -c option."""
    value_options = {"-o", "+o", "-O", "+O", "--init-file", "--rcfile"}
    index = shell_index + 1
    while index < len(tokens):
        token = tokens[index]
        if token in value_options:
            index += 2
            continue
        if token.startswith(("-o", "+o", "-O", "+O")) and len(token) > 2:
            index += 1
            continue
        if token.startswith(("--init-file=", "--rcfile=")):
            index += 1
            continue
        if token == "--":
            return None
        if token.startswith("-") and not token.startswith("--") and "c" in token[1:]:
            return tokens[index + 1] if index + 1 < len(tokens) else None
        if token.startswith("-"):
            index += 1
            continue
        return None
    return None


def _inline_shell_environment(
    prefix: list[_ShellWord], initial: _ExecutionContext | None = None
) -> _ExecutionContext | None:
    remaining = list(prefix)
    context = initial or _ExecutionContext(environment={})
    environment = dict(context.environment)
    while remaining and remaining[0].assignment:
        match = re.fullmatch(
            r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", remaining.pop(0).value, re.S
        )
        if match:
            environment[match.group(1)] = match.group(2)
    context = _ExecutionContext(
        environment=environment,
        read_success_coupled=context.read_success_coupled,
        repository_scope_changed=context.repository_scope_changed,
        host_environment_reset=context.host_environment_reset,
        host_environment_uncertain=context.host_environment_uncertain,
        working_directory=context.working_directory,
    )
    shell_builtin_allowed = True
    while True:
        if not remaining:
            return context

        wrapper = Path(remaining[0].value).name
        if wrapper == "env":
            env_consumption = _consume_env_wrapper([word.value for word in remaining])
            if env_consumption is None or env_consumption.split_command is not None:
                return None
            context = _apply_env_consumption(context, env_consumption)
            del remaining[: env_consumption.span]
            shell_builtin_allowed = False
            continue

        if wrapper == "command":
            if not shell_builtin_allowed:
                return None
            remaining.pop(0)
            while remaining and remaining[0].value.startswith("-"):
                token = remaining.pop(0).value
                if token in {"-V", "-v"}:
                    return None
                if token == "--":
                    break
                if token != "-p":
                    return None
            shell_builtin_allowed = False
            continue

        if wrapper == "exec":
            if not shell_builtin_allowed:
                return None
            remaining.pop(0)
            while remaining and remaining[0].value.startswith("-"):
                token = remaining.pop(0).value
                if token == "--":
                    break
                if token == "-a":
                    if not remaining:
                        return None
                    remaining.pop(0)
                    continue
                if token not in {"-c", "-l"}:
                    return None
            shell_builtin_allowed = False
            continue

        consumed = _consume_exec_wrapper(
            [word.value for word in remaining],
            EXEC_THROUGH_WRAPPERS | SHELL_ONLY_EXEC_WRAPPERS,
        )
        if consumed is None:
            return None
        context = _apply_wrapper_consumption(context, consumed)
        del remaining[: consumed.span]
        shell_builtin_allowed = False


def _executable_shell_position(
    words: list[_ShellWord],
    shell_index: int,
    initial: _ExecutionContext | None = None,
) -> _ExecutionContext | None:
    segment_start = 0
    for index in range(shell_index - 1, -1, -1):
        word = words[index]
        if word.command_boundary:
            segment_start = index + 1
            break
    prefix = words[segment_start:shell_index]
    reserved_prefixes = {"!", "do", "elif", "else", "if", "then", "until", "while"}
    changed = True
    while changed:
        changed = False
        while (
            prefix
            and prefix[0].unquoted
            and prefix[0].value in reserved_prefixes | {"time"}
        ):
            reserved = prefix.pop(0).value
            changed = True
            if reserved == "time":
                while prefix and prefix[0].value.startswith("-"):
                    prefix.pop(0)
        if prefix and prefix[0].unquoted and prefix[0].value == "{":
            prefix.pop(0)
            changed = True
    return _inline_shell_environment(prefix, initial)


@dataclass(frozen=True)
class _ExtractedHeredoc:
    body: str
    quoted: bool
    shell_context: _ExecutionContext | None


def _parse_heredoc_delimiter(
    command: str, start: int
) -> tuple[str, bool, bool, int] | None:
    """Parse a static heredoc operator starting at ``<<`` (excluding ``<<<``)."""
    if not command.startswith("<<", start) or command.startswith("<<<", start):
        return None
    index = start + 2
    strip_tabs = False
    if index < len(command) and command[index] == "-":
        strip_tabs = True
        index += 1
    while index < len(command) and command[index] in " \t":
        index += 1
    if index >= len(command) or command[index] in "\r\n;&|()<>":
        return None
    chars: list[str] = []
    quoted = False
    while index < len(command):
        char = command[index]
        if char in " \t\r\n;&|()<>":
            break
        if char == "'":
            quoted = True
            end = command.find("'", index + 1)
            if end < 0 or "\n" in command[index + 1 : end]:
                return None
            chars.append(command[index + 1 : end])
            index = end + 1
            continue
        if char == '"':
            quoted = True
            index += 1
            while index < len(command) and command[index] != '"':
                if command[index] == "\n":
                    return None
                if command[index] == "\\" and index + 1 < len(command):
                    index += 1
                chars.append(command[index])
                index += 1
            if index >= len(command):
                return None
            index += 1
            continue
        if char == "\\" and index + 1 < len(command) and command[index + 1] != "\n":
            quoted = True
            chars.append(command[index + 1])
            index += 2
            continue
        if char in "$`":
            return None
        chars.append(char)
        index += 1
    delimiter = "".join(chars)
    if not delimiter:
        return None
    return delimiter, strip_tabs, quoted, index


def _heredoc_command_substitutions(body: str) -> Iterable[str]:
    """Yield executable dollar-paren and backtick substitutions from an unquoted heredoc body."""
    index = 0
    while index < len(body):
        char = body[index]
        if char == "\\" and index + 1 < len(body):
            index += 2
            continue
        if char == "`":
            end = index + 1
            while end < len(body):
                if body[end] == "\\":
                    end += 2
                    continue
                if body[end] == "`":
                    yield body[index + 1 : end]
                    index = end + 1
                    break
                end += 1
            else:
                return
            continue
        if char == "$" and index + 1 < len(body) and body[index + 1] == "(":
            start = index + 2
            end = start
            depth = 1
            inner_quote = ""
            while end < len(body):
                inner = body[end]
                if inner == "\\" and inner_quote != "'":
                    end += 2
                    continue
                if inner_quote == "'":
                    if inner == "'":
                        inner_quote = ""
                    end += 1
                    continue
                if inner == "'" and not inner_quote:
                    inner_quote = "'"
                elif inner == '"':
                    inner_quote = (
                        ""
                        if inner_quote == '"'
                        else ('"' if not inner_quote else inner_quote)
                    )
                elif not inner_quote and inner == "(":
                    depth += 1
                elif not inner_quote and inner == ")":
                    depth -= 1
                    if depth == 0:
                        yield body[start:end]
                        index = end + 1
                        break
                end += 1
            else:
                return
            continue
        index += 1


def _heredoc_shell_context(
    before_text: str, after_text: str, initial: _ExecutionContext
) -> _ExecutionContext | None:
    """Return execution context if a shell interpreter owns the heredoc's pipeline."""
    before_words = _tokenize_shell_words(before_text)
    before_start = 0
    for index in range(len(before_words) - 1, -1, -1):
        word = before_words[index]
        if word.command_boundary and word.value not in {"|", "|&"}:
            before_start = index + 1
            break
    after_words = _tokenize_shell_words(after_text)
    after_end = len(after_words)
    for index, word in enumerate(after_words):
        if word.command_boundary and word.value not in {"|", "|&"}:
            after_end = index
            break
    pipeline_words = before_words[before_start:] + after_words[:after_end]
    for index, word in enumerate(pipeline_words):
        if Path(word.value).name not in {"bash", "dash", "ksh", "sh", "zsh"}:
            continue
        context = _executable_shell_position(pipeline_words, index, initial)
        if context is not None:
            return context
    return None


def _extract_shell_heredocs(
    command: str, initial: _ExecutionContext
) -> tuple[str, list[_ExtractedHeredoc]]:
    """Strip terminated static heredoc bodies from outer shell text while preserving executable bodies."""
    if "<<" not in command:
        return command, []
    output: list[str] = []
    heredocs: list[_ExtractedHeredoc] = []
    pending: list[tuple[str, bool, bool, int, int, str]] = []
    subshell_frames: list[tuple[str, int, int]] = []
    quote = ""
    word_start = True
    line_start = 0
    index = 0
    while index < len(command):
        char = command[index]
        if char == "\\" and quote != "'" and index + 1 < len(command):
            output.append(char)
            output.append(command[index + 1])
            word_start = False
            index += 2
            continue
        if quote:
            if (
                quote == '"'
                and command.startswith("$(", index)
                and not command.startswith("$((", index)
            ):
                output.append("$(")
                subshell_frames.append((quote, 0, len(output)))
                quote = ""
                word_start = True
                index += 2
                continue
            output.append(char)
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
            word_start = False
            output.append(char)
            index += 1
            continue
        if char == "#" and word_start:
            end = command.find("\n", index)
            if end < 0:
                output.append(command[index:])
                break
            output.append(command[index:end])
            index = end
            continue
        if command.startswith("$((", index) or (
            word_start and command.startswith("((", index)
        ):
            arith_start = index
            open_len = 3 if command.startswith("$((", index) else 2
            scan = index + open_len
            depth = 1
            while scan < len(command) and depth > 0:
                if command.startswith("((", scan):
                    depth += 1
                    scan += 2
                elif command.startswith("))", scan):
                    depth -= 1
                    scan += 2
                else:
                    scan += 1
            output.append(command[arith_start:scan])
            word_start = False
            index = scan
            continue
        if subshell_frames and char == "(":
            saved_quote, paren_depth, frame_start = subshell_frames[-1]
            subshell_frames[-1] = (saved_quote, paren_depth + 1, frame_start)
            output.append(char)
            word_start = True
            index += 1
            continue
        if subshell_frames and char == ")":
            saved_quote, paren_depth, frame_start = subshell_frames[-1]
            if paren_depth > 0:
                subshell_frames[-1] = (saved_quote, paren_depth - 1, frame_start)
                word_start = True
            else:
                subshell_frames.pop()
                quote = saved_quote
                word_start = False
            output.append(char)
            index += 1
            continue
        if command.startswith("<<", index):
            parsed = _parse_heredoc_delimiter(command, index)
            if parsed is not None:
                delimiter, strip_tabs, quoted, next_index = parsed
                scope_start = (
                    max(line_start, subshell_frames[-1][2])
                    if subshell_frames
                    else line_start
                )
                pending.append(
                    (
                        delimiter,
                        strip_tabs,
                        quoted,
                        len(output),
                        scope_start,
                        command[index:next_index],
                    )
                )
                output.append(" ")
                word_start = True
                index = next_index
                continue
        if char == "\n":
            line_end = len(output)
            output.append("\n")
            line_start = len(output)
            word_start = True
            index += 1
            if pending:
                probe = index
                staged: list[_ExtractedHeredoc] = []
                all_terminated = True
                for delimiter, strip_tabs, quoted, out_pos, scope_start, _ in pending:
                    body_lines: list[str] = []
                    found = False
                    while probe < len(command):
                        end = command.find("\n", probe)
                        end = len(command) if end < 0 else end
                        raw_line = command[probe:end]
                        probe = end + (end < len(command))
                        candidate = raw_line.rstrip("\r")
                        if (candidate.lstrip("\t") if strip_tabs else candidate) == delimiter:
                            found = True
                            break
                        body_lines.append(raw_line)
                    if not found:
                        all_terminated = False
                        break
                    shell_context = _heredoc_shell_context(
                        "".join(output[scope_start:out_pos]),
                        "".join(output[out_pos + 1 : line_end]),
                        initial,
                    )
                    staged.append(
                        _ExtractedHeredoc(
                            body="\n".join(body_lines),
                            quoted=quoted,
                            shell_context=shell_context,
                        )
                    )
                if all_terminated:
                    heredocs.extend(staged)
                    index = probe
                else:
                    for _, _, _, out_pos, _, raw_redir in pending:
                        output[out_pos] = raw_redir
                pending.clear()
            continue
        word_start = char in " \t\r\n;&|()<>"
        output.append(char)
        index += 1
    if pending:
        for _, _, _, out_pos, _, raw_redir in pending:
            output[out_pos] = raw_redir
    return "".join(output), heredocs


def _segments_containing_gh(
    command: str,
    *,
    depth: int = 0,
    env_expansion_depth: int = 0,
    read_context_eligible: bool = True,
    initial: _ExecutionContext | None = None,
    literal_context_known: bool = True,
) -> Iterable[tuple[list[str], bool, _ExecutionContext]]:
    initial = initial or _ExecutionContext(environment={})
    current = initial
    outer_command, heredocs = _extract_shell_heredocs(command, initial)
    tokens = _tokenize_shell(outer_command)
    shell_words = _tokenize_shell_words(outer_command)
    # Only transfer provenance when both parsers agree on every word. Synthetic
    # env -S reconstruction is deliberately excluded: quoting added by shlex.join
    # cannot prove that the original shell did not interpolate a remainder.
    aligned = len(shell_words) == len(tokens) and all(
        word.value == token
        or (
            word.literal and word.value == token.replace("\\$", "$").replace("\\`", "`")
        )
        for token, word in zip(tokens, shell_words)
    )
    if literal_context_known and aligned:
        tokens = [
            _LiteralShellToken(word.value) if word.literal else token
            for token, word in zip(tokens, shell_words, strict=True)
        ]
    if depth < MAX_NESTED_SHELL_DEPTH:
        for substitution in _command_substitutions(outer_command):
            yield from _segments_containing_gh(
                substitution,
                depth=depth + 1,
                env_expansion_depth=env_expansion_depth,
                read_context_eligible=read_context_eligible,
                initial=initial,
            )
        for heredoc in heredocs:
            if heredoc.shell_context is not None:
                yield from _segments_containing_gh(
                    heredoc.body,
                    depth=depth + 1,
                    env_expansion_depth=env_expansion_depth,
                    read_context_eligible=read_context_eligible,
                    initial=heredoc.shell_context,
                    literal_context_known=literal_context_known and heredoc.quoted,
                )
            elif not heredoc.quoted:
                for substitution in _heredoc_command_substitutions(heredoc.body):
                    yield from _segments_containing_gh(
                        substitution,
                        depth=depth + 1,
                        env_expansion_depth=env_expansion_depth,
                        read_context_eligible=read_context_eligible,
                        initial=initial,
                    )
        shell_tokens = [word.value for word in shell_words]
        for index, word in enumerate(shell_words):
            if Path(word.value).name not in {"bash", "dash", "ksh", "sh", "zsh"}:
                continue
            shell_context = _executable_shell_position(shell_words, index, initial)
            if shell_context is None:
                continue
            nested_command = _shell_command_argument(shell_tokens, index)
            if nested_command is not None:
                yield from _segments_containing_gh(
                    nested_command,
                    depth=depth + 1,
                    env_expansion_depth=env_expansion_depth,
                    read_context_eligible=read_context_eligible,
                    initial=shell_context,
                    literal_context_known=(
                        literal_context_known
                        and all(
                            word.literal
                            for word in shell_words
                            if word.value == nested_command
                        )
                    ),
                )
    elif re.search(r"(?:^|[\s;&|(`])(?:[^\s;&|()]*/)?gh(?:\s|$)", command):
        # A pathological wrapper chain should fail closed instead of hiding a
        # command merely because the defensive recursion budget was exhausted.
        yield ["gh", "unknown", "nested-shell"], False, initial
    has_control_operator = any(
        token and set(token) <= {";", "&", "|", "\n"} for token in tokens
    )
    segment: list[str] = []
    for token in tokens + [";"]:
        if token and set(token) <= {";", "&", "|", "\n"}:
            if env_expansion_depth < MAX_NESTED_SHELL_DEPTH:
                for env_index, part in enumerate(segment):
                    if Path(part).name != "env":
                        continue
                    prefix_context = _inline_environment(segment[:env_index], current)
                    if prefix_context is None:
                        continue
                    env_consumption = _consume_env_wrapper(segment[env_index:])
                    if (
                        env_consumption is None
                        or env_consumption.split_command is None
                        or any(
                            marker in env_consumption.split_command
                            for marker in ("$", "`")
                        )
                    ):
                        continue
                    try:
                        split_tokens = shlex.split(env_consumption.split_command)
                    except ValueError:
                        continue
                    split_context = _apply_env_consumption(
                        prefix_context, env_consumption
                    )
                    remainder = segment[env_index + env_consumption.span :]
                    expanded = [*split_tokens, *remainder]
                    if not expanded:
                        continue
                    yield from _segments_containing_gh(
                        shlex.join(["env", *expanded]),
                        depth=depth,
                        env_expansion_depth=env_expansion_depth + 1,
                        read_context_eligible=(
                            read_context_eligible and not has_control_operator
                        ),
                        initial=split_context,
                        literal_context_known=False,
                    )
                    break
            candidates: list[tuple[int, _ExecutionContext]] = []
            for gh_index, part in enumerate(segment):
                if not _gh_token(part):
                    continue
                context = _inline_environment(segment[:gh_index], current)
                if context is not None:
                    candidates.append((gh_index, context))
            if candidates:
                gh_index, context = candidates[0]
                normalized = ["gh"] + segment[gh_index + 1 :]
                if (
                    "GH_REPO" in context.environment
                    and _flag_value(normalized, "--repo", "-R") is None
                ):
                    normalized.extend(["--repo", context.environment["GH_REPO"]])
                if (
                    "GH_HOST" in context.environment
                    and _flag_value(normalized, "--hostname") is None
                ):
                    normalized.extend(["--hostname", context.environment["GH_HOST"]])
                elif (
                    context.host_environment_uncertain
                    and _flag_value(normalized, "--hostname") is None
                ):
                    normalized.extend(["--hostname", WRAPPER_UNKNOWN_HOST_SENTINEL])
                elif (
                    context.host_environment_reset
                    and _flag_value(normalized, "--hostname") is None
                ):
                    normalized.extend(["--hostname", "github.com"])
                read_eligible = (
                    depth == 0
                    and read_context_eligible
                    and not has_control_operator
                    and len(candidates) == 1
                    and context.read_success_coupled
                )
                yield normalized, read_eligible, context
            # A cd segment changes the directory the following segments run
            # in, but only when its terminator guarantees it took effect: after
            # || means the next command runs precisely because the cd failed, and a
            # pipe confines the cd to its own subshell.
            if set(token) <= {";", "\n"} or token == "&&":
                is_cd, cd_directory = _cd_segment_directory(
                    segment, current.working_directory
                )
                if is_cd:
                    if cd_directory is None:
                        current = replace(
                            current,
                            repository_scope_changed=True,
                            working_directory=None,
                        )
                    else:
                        current = replace(current, working_directory=cd_directory)
            segment = []
        else:
            segment.append(token)


def _flag_value(tokens: list[str], *names: str) -> str | None:
    for index, token in enumerate(tokens):
        for name in names:
            if token == name and index + 1 < len(tokens):
                return tokens[index + 1]
            if token.startswith(f"{name}="):
                return token.split("=", 1)[1]
            if len(name) == 2 and token.startswith(name) and token != name:
                return token[len(name) :].removeprefix("=")
    return None


def _flag_values(tokens: list[str], *names: str) -> Iterable[str]:
    for index, token in enumerate(tokens):
        for name in names:
            if token == name and index + 1 < len(tokens):
                yield tokens[index + 1]
            elif token.startswith(f"{name}="):
                value = token.split("=", 1)[1]
                yield (
                    _LiteralShellToken(value)
                    if isinstance(token, _LiteralShellToken)
                    else value
                )
            elif len(name) == 2 and token.startswith(name) and token != name:
                value = token[len(name) :].removeprefix("=")
                yield (
                    _LiteralShellToken(value)
                    if isinstance(token, _LiteralShellToken)
                    else value
                )


def _read_query_value(
    value: str, cwd: str | None, *, literal: bool = False
) -> tuple[str, bool]:
    if not value.startswith("@"):
        # Interpolated text is kept so classification can still spot a
        # top-level mutation keyword, but it is never "known": it cannot
        # authorize a write or bind an exact target.
        static_document = literal and bool(
            re.match(r"\s*(?:query\b|mutation\b|subscription\b|\{)", value)
        )
        return value, static_document or ("$" not in value and "`" not in value)
    if value == "@-":
        return "", False
    path = Path(value[1:])
    if not path.is_absolute():
        if cwd is None:
            return "", False
        path = Path(cwd) / path
    try:
        if path.stat().st_size > 128_000:
            return "", False
        return path.read_text(encoding="utf-8", errors="replace"), True
    except OSError:
        return "", False


def _dynamic_shell_value(value: str | None) -> bool:
    if not value:
        return False
    return bool(re.search(r"\$|`|<\(|>\(|[*?\[]", value))


def _dynamic_api_endpoint(endpoint: str | None) -> bool:
    if not endpoint:
        return False
    path_part, sep, query_part = endpoint.partition("?")
    if _dynamic_shell_value(path_part):
        return True
    if not sep:
        return False
    if not re.match(r"[A-Za-z0-9_.-]+=", query_part):
        return True
    return bool(re.search(r"\$|`|<\(|>\(|[*?\[]", query_part))


def _graphql_input_document(
    tokens: list[str], cwd: str | None
) -> tuple[dict[str, Any] | None, bool]:
    input_value = _flag_value(tokens, "--input")
    if not input_value:
        return None, True
    if input_value == "-" or _dynamic_shell_value(input_value):
        return None, False
    path = Path(input_value)
    if not path.is_absolute():
        if cwd is None:
            return None, False
        path = Path(cwd) / path
    try:
        if path.stat().st_size > 128_000:
            return None, False
        document = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None, False
    return (document, True) if isinstance(document, dict) else (None, False)


def _graphql_query_texts(tokens: list[str], cwd: str | None) -> list[tuple[str, bool]]:
    queries: list[tuple[str, bool]] = []
    for field in _flag_values(tokens, "-f", "-F", "--field", "--raw-field"):
        key, separator, value = field.partition("=")
        if separator and key == "query":
            queries.append(
                _read_query_value(
                    value, cwd, literal=isinstance(field, _LiteralShellToken)
                )
            )
    if queries:
        return queries

    document, known = _graphql_input_document(tokens, cwd)
    if not known:
        return [("", False)]
    if document is None:
        return []
    query = document.get("query")
    return [(query, True)] if isinstance(query, str) else [("", False)]


def _graphql_operation_name(
    tokens: list[str], cwd: str | None
) -> tuple[str | None, bool]:
    values: list[str] = []
    for field in _flag_values(tokens, "-f", "-F", "--field", "--raw-field"):
        key, separator, value = field.partition("=")
        if separator and key == "operationName":
            resolved, known = _read_query_value(
                value, cwd, literal=isinstance(field, _LiteralShellToken)
            )
            if not known:
                return None, False
            values.append(resolved)
    if values:
        return values[-1], True
    document, known = _graphql_input_document(tokens, cwd)
    if not known:
        return None, False
    if document is None or document.get("operationName") is None:
        return None, True
    operation_name = document.get("operationName")
    return (operation_name, True) if isinstance(operation_name, str) else (None, False)


def _graphql_operation_text(query: str) -> str:
    without_block_strings = re.sub(r'""".*?"""', " ", query, flags=re.S)
    without_strings = re.sub(r'"(?:\\.|[^"\\])*"', " ", without_block_strings)
    return re.sub(r"#[^\n]*", " ", without_strings)


def _graphql_operations(query: str) -> list[tuple[str, str | None]]:
    tokens = re.findall(
        r"\$[A-Za-z_][A-Za-z0-9_]*|[A-Za-z_][A-Za-z0-9_]*|[{}()\[\]@]",
        _graphql_operation_text(query),
    )
    operations: list[tuple[str, str | None]] = []
    at_definition_boundary = True
    in_header = False
    selection_depth = 0
    parenthesis_depth = 0
    bracket_depth = 0
    for index, token in enumerate(tokens):
        if selection_depth:
            if token == "{":
                selection_depth += 1
            elif token == "}":
                selection_depth -= 1
                if selection_depth == 0:
                    at_definition_boundary = True
            continue

        lowered = token.lower()
        if at_definition_boundary:
            if token == "{":
                operations.append(("query", None))
                selection_depth = 1
                at_definition_boundary = False
            elif lowered in {"mutation", "query", "subscription"}:
                name = None
                if index + 1 < len(tokens) and re.fullmatch(
                    r"[A-Za-z_][A-Za-z0-9_]*", tokens[index + 1]
                ):
                    name = tokens[index + 1]
                operations.append((lowered, name))
                at_definition_boundary = False
                in_header = True
                parenthesis_depth = 0
                bracket_depth = 0
            elif lowered == "fragment":
                at_definition_boundary = False
                in_header = True
                parenthesis_depth = 0
                bracket_depth = 0
            continue

        if not in_header:
            continue
        if token == "(":
            parenthesis_depth += 1
        elif token == ")":
            parenthesis_depth = max(0, parenthesis_depth - 1)
        elif token == "[":
            bracket_depth += 1
        elif token == "]":
            bracket_depth = max(0, bracket_depth - 1)
        elif token == "{" and parenthesis_depth == 0 and bracket_depth == 0:
            selection_depth = 1
            in_header = False
    return operations or [("query", None)]


def _graphql_operation_kind(query: str, operation_name: str | None = None) -> str:
    operations = _graphql_operations(query)
    if operation_name is not None:
        selected = [kind for kind, name in operations if name == operation_name]
        return selected[0] if len(selected) == 1 else "unknown"
    if len(operations) == 1:
        return operations[0][0]
    # Without an operationName, a multi-operation request should fail at the
    # server. Treat any contained mutation conservatively in case a wrapper
    # supplies selection data outside the visible command.
    return "mutation" if any(kind == "mutation" for kind, _ in operations) else "query"


def _api_endpoint(tokens: list[str]) -> str:
    index = 2
    while index < len(tokens):
        token = tokens[index]
        if token in FLAGS_WITH_VALUES:
            index += 2
            continue
        if any(token.startswith(f"{flag}=") for flag in FLAGS_WITH_VALUES):
            index += 1
            continue
        if any(
            len(flag) == 2 and token.startswith(flag) and token != flag
            for flag in FLAGS_WITH_VALUES
        ):
            index += 1
            continue
        if token.startswith("-"):
            index += 1
            continue
        return token
    return ""


def _api_kind(tokens: list[str], cwd: str | None) -> str:
    method_value = _flag_value(tokens, "--method", "-X") or ""
    if _dynamic_shell_value(method_value):
        return "unknown"
    method = method_value.upper()
    endpoint = _api_endpoint(tokens)
    if endpoint == "graphql":
        queries = _graphql_query_texts(tokens, cwd)
        operation_name, operation_name_known = _graphql_operation_name(tokens, cwd)
        if not operation_name_known or any(not known for _, known in queries):
            # Shell interpolation makes the exact request uncertain, but a
            # visible top-level mutation keyword still marks a write so the
            # readback rule tracks it. Anything else stays unknown: it can
            # neither authorize nor count.
            for query, _ in queries:
                if not query:
                    continue
                if operation_name_known:
                    visible_kind = _graphql_operation_kind(query, operation_name)
                    if visible_kind == "mutation":
                        return "write"
                elif any(kind == "mutation" for kind, _ in _graphql_operations(query)):
                    return "write"
            return "unknown"
        if any(
            _graphql_operation_kind(query, operation_name) in {"mutation", "unknown"}
            for query, _ in queries
        ):
            return "write"
        return "read"
    if method in {"POST", "PATCH", "PUT", "DELETE"}:
        return "write"
    if method in {"GET", "HEAD"}:
        return "read"
    if method:
        return "write"
    if (
        next(
            iter(_flag_values(tokens, "-f", "-F", "--field", "--raw-field", "--input")),
            None,
        )
        is not None
    ):
        return "write"
    return "read"


def _graphql_fields(tokens: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for field in _flag_values(tokens, "-f", "-F", "--field", "--raw-field"):
        key, separator, value = field.partition("=")
        if separator and key != "query":
            fields[key] = value
    return fields


def _target_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


GRAPHQL_NODE_ID_FIELDS = (
    "pullRequestId",
    "issueId",
    "subjectId",
    "repositoryId",
    "threadId",
    "id",
)


def _graphql_bound_target_fields(tokens: list[str], cwd: str | None) -> set[str]:
    queries = _graphql_query_texts(tokens, cwd)
    if len(queries) != 1 or not queries[0][1]:
        return set()
    query = queries[0][0]
    operations = _graphql_operations(query)
    if len(operations) != 1:
        return set()
    operation_name, operation_name_known = _graphql_operation_name(tokens, cwd)
    if not operation_name_known:
        return set()
    if operation_name is not None and operations[0][1] != operation_name:
        return set()
    operation_text = _graphql_operation_text(query)
    bound_fields = {
        key
        for key in GRAPHQL_NODE_ID_FIELDS
        if re.search(rf"\b{re.escape(key)}\s*:\s*\${re.escape(key)}\b", operation_text)
    }
    repository_call = re.search(
        r"\brepository\s*\((?=[^)]*\bowner\s*:\s*\$owner\b)"
        r"(?=[^)]*\bname\s*:\s*\$name\b)[^)]*\)",
        operation_text,
        re.S,
    )
    if repository_call:
        bound_fields.update({"owner", "name"})
        if re.search(
            r"\b(?:pullRequest|issue|issueOrPullRequest)\s*\("
            r"[^)]*\bnumber\s*:\s*\$number\b[^)]*\)",
            operation_text,
            re.S,
        ):
            bound_fields.add("number")
    return bound_fields


def _graphql_single_root(lexemes: list[str]) -> bool:
    """A second root field or root fragment may address an unrecognized target."""
    depth = parentheses = roots = 0
    previous = ""
    for value in lexemes:
        if value == "(":
            parentheses += 1
        elif value == ")":
            parentheses -= 1
        elif not parentheses:
            if value == "{":
                depth += 1
            elif value == "}":
                depth -= 1
            elif depth == 1:
                if value == ".":
                    return False
                if re.fullmatch(r"[A-Za-z_]\w*", value) and previous not in {":", "@"}:
                    roots += 1
        previous = value
    return roots == 1


def _graphql_node_target(tokens: list[str], cwd: str | None) -> str | None:
    """Resolve one statically bound node; ambiguous or opaque requests stay unknown.

    The lexical scan keeps GraphQL strings atomic, so text inside comment bodies
    cannot masquerade as an argument. All recognized node references must resolve
    to the same value; a multi-target request must never inherit the first ID.
    """
    queries = _graphql_query_texts(tokens, cwd)
    if len(queries) != 1 or not queries[0][1]:
        return None
    query = queries[0][0]
    # Block strings have escaped-triple-quote rules that this small lexical
    # classifier does not implement. Their contents must never supply a target.
    if '"""' in query:
        return None
    operations = _graphql_operations(query)
    selected, known = _graphql_operation_name(tokens, cwd)
    if len(operations) != 1 or not known:
        return None
    if selected is not None and operations[0][1] != selected:
        return None
    fields = _graphql_fields(tokens)
    lexemes = [
        value
        for value in re.findall(
            r'""".*?"""|"(?:\\.|[^"\\])*"|#[^\n]*|\$[A-Za-z_]\w*|[A-Za-z_]\w*|[^\s,]',
            query,
            flags=re.S,
        )
        if not value.startswith("#")
    ]
    if not _graphql_single_root(lexemes):
        return None
    targets = set()
    for index, key in enumerate(lexemes[:-2]):
        if key not in GRAPHQL_NODE_ID_FIELDS:
            continue
        if lexemes[index + 1] != ":":
            continue
        value = lexemes[index + 2]
        if value.startswith("$"):
            value = fields.get(value[1:], "")
            if not value or value.startswith("@") or _dynamic_shell_value(value):
                return None
        elif value.startswith('"') and not value.startswith('"""'):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return None
            if not value:
                return None
        else:
            # A variable declaration such as "$id:ID!" is not a node binding.
            continue
        targets.add(value)
    return next(iter(targets)) if len(targets) == 1 else None


def _graphql_target(
    tokens: list[str], cwd: str | None, repo: str
) -> tuple[str, str, str]:
    fields = _graphql_fields(tokens)
    bound_fields = _graphql_bound_target_fields(tokens, cwd)
    owner, name = fields.get("owner"), fields.get("name")
    bound_repo = (
        owner
        and name
        and {"owner", "name"} <= bound_fields
        and not owner.startswith("@")
        and not name.startswith("@")
        and not any(char in owner + name for char in "$`")
    )
    if bound_repo:
        repo = f"{owner}/{name}"
    node = _graphql_node_target(tokens, cwd)
    if node is not None:
        return repo, f"graphql-node:{_target_digest(node)}", f"{repo}:graphql-node"
    queries = _graphql_query_texts(tokens, cwd)
    known_queries = [query for query, known in queries if known]
    scope = (
        "\n".join(known_queries) if len(known_queries) == len(queries) else "unknown"
    )
    operation_name, operation_name_known = _graphql_operation_name(tokens, cwd)
    selection = operation_name if operation_name_known else "unknown"
    scope = f"{scope}\noperationName:{selection or '<unspecified>'}"
    return repo, f"graphql:{_target_digest(scope)}", f"{repo}:graphql"


def _gh_value_flags(group: str, action: str) -> set[str]:
    boolean_flags = GH_ACTION_BOOLEAN_FLAGS.get((group, action), set())
    return (
        GH_VALUE_FLAGS | GH_ACTION_VALUE_FLAGS.get((group, action), set())
    ) - boolean_flags


def _is_gh_help_request(tokens: list[str], group: str, action: str) -> bool:
    if group in IGNORED_GROUPS:
        return True
    value_flags = _gh_value_flags(group, action)
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            return False
        if token in value_flags:
            index += 2
            continue
        if token in {"--help", "-h"} or token.startswith("--help="):
            return True
        index += 1
    return False


def _positional_candidates(tokens: list[str], group: str, action: str) -> list[str]:
    candidates: list[str] = []
    value_flags = _gh_value_flags(group, action)
    index = 3
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            candidates.extend(tokens[index + 1 :])
            break
        if token in value_flags:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        candidates.append(token)
        index += 1
    return candidates


def _immediate_target(tokens: list[str], group: str, action: str) -> str | None:
    if action not in TARGETED_ACTIONS.get(group, set()):
        return None
    if group == "run" and action in {"view", "rerun"}:
        job_target = _flag_value(tokens, "--job", "-j")
        if job_target:
            return f"job:{job_target}"
    candidates = _positional_candidates(tokens, group, action)
    for candidate in candidates:
        if re.search(r"https?://", candidate):
            return candidate
    if group in {"pr", "issue"}:
        # Prefer a definite number so an unrecognized value flag's argument
        # ("--json state 11") cannot displace the numbered target.
        for candidate in candidates:
            if re.fullmatch(r"\d+", candidate):
                return candidate
    return candidates[0] if candidates else None


_ORG_OR_USER_REPOS_ENDPOINT = re.compile(
    r"^(?:https?://[^/]+/)?(orgs|users)/([^/$`{}:]+)/repos$"
)
_EXACT_REPO_ENDPOINT = re.compile(
    r"^(?:https?://[^/]+/)?repos/([^/$`{}:]+/[^/$`{}:]+)$"
)
_LITERAL_GITHUB_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_LITERAL_GITHUB_USERNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]{0,38})$")
_LITERAL_GITHUB_REPO_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_EXACT_REPO_CREATE_KEY = re.compile(
    r"^(?P<host_prefix>github:[^:]+):(?P<owner>[^/:]+)/[^/:]+:repo:create$"
)


def _valid_literal_owner(value: str | None) -> bool:
    return bool(
        value
        and not _dynamic_shell_value(value)
        and _LITERAL_GITHUB_OWNER.fullmatch(value)
        and value not in {"unknown-repo", "unknown-dynamic-repo"}
    )


def _valid_literal_username(value: str | None) -> bool:
    return bool(
        value
        and not _dynamic_shell_value(value)
        and _LITERAL_GITHUB_USERNAME.fullmatch(value)
    )


def _valid_literal_repo_name(value: str | None) -> bool:
    return bool(
        value
        and value not in {".", ".."}
        and not _dynamic_shell_value(value)
        and _LITERAL_GITHUB_REPO_NAME.fullmatch(value)
    )


def _valid_literal_repo(repo_value: str | None) -> bool:
    if not repo_value or "/" not in repo_value:
        return False
    owner, _, name = repo_value.partition("/")
    return _valid_literal_owner(owner) and _valid_literal_repo_name(name)


def _api_create_repo_name(tokens: list[str]) -> tuple[str | None, bool]:
    """Extract a single literal repository name from POST orgs/<owner>/repos flags."""
    if _flag_value(tokens, "--input") is not None:
        return None, True
    names: list[str] = []
    for field in _flag_values(tokens, "-f", "-F", "--field", "--raw-field"):
        key, sep, value = field.partition("=")
        if sep and key == "name":
            names.append(value)
    if not names:
        return None, True
    if len(names) != 1:
        return None, False
    candidate = names[0]
    if candidate.startswith("@") or not _valid_literal_repo_name(candidate):
        return None, False
    return candidate, True


def _operation_has_dynamic_scope(tokens: list[str]) -> bool:
    explicit_repo = _flag_value(tokens, "--repo", "-R")
    if _dynamic_shell_value(explicit_repo):
        return True
    group = tokens[1] if len(tokens) > 1 else "unknown"
    action = tokens[2] if len(tokens) > 2 else ""
    if group == "api":
        endpoint = _api_endpoint(tokens)
        if _dynamic_api_endpoint(endpoint):
            return True
        if endpoint == "graphql":
            target_fields = _graphql_fields(tokens)
            return any(
                target_fields.get(key, "").startswith("@")
                or _dynamic_shell_value(target_fields.get(key))
                for key in (
                    "owner",
                    "name",
                    "number",
                    *GRAPHQL_NODE_ID_FIELDS,
                )
            )
        normalized_endpoint = endpoint.split("?", 1)[0].strip("/")
        org_repos_match = _ORG_OR_USER_REPOS_ENDPOINT.fullmatch(normalized_endpoint)
        if (
            org_repos_match
            and org_repos_match.group(1) == "orgs"
            and _api_kind(tokens, None) == "write"
        ):
            _, name_ok = _api_create_repo_name(tokens)
            if not name_ok:
                return True
        return False
    if group == "repo" and action in {"list", "create"}:
        candidates = _positional_candidates(tokens, group, action)
        return bool(candidates and _dynamic_shell_value(candidates[0]))
    if group == "run" and action == "list":
        return _dynamic_shell_value(_flag_value(tokens, "--workflow", "-w"))
    return _dynamic_shell_value(_immediate_target(tokens, group, action))


def _has_explicit_repository_scope(tokens: list[str], cwd: str | None) -> bool:
    explicit_repo = _flag_value(tokens, "--repo", "-R")
    if explicit_repo and not _dynamic_shell_value(explicit_repo):
        return True
    group = tokens[1] if len(tokens) > 1 else "unknown"
    action = tokens[2] if len(tokens) > 2 else ""
    if group == "api":
        endpoint = _api_endpoint(tokens).split("?", 1)[0]
        if re.search(r"(?:^|/)repos/[^/$`{}:]+/[^/$`{}:]+(?:/|$)", endpoint):
            return True
        org_repos_match = _ORG_OR_USER_REPOS_ENDPOINT.fullmatch(endpoint.strip("/"))
        if org_repos_match:
            return _valid_literal_owner(org_repos_match.group(2))
        if endpoint == "graphql":
            fields = _graphql_fields(tokens)
            bound_fields = _graphql_bound_target_fields(tokens, cwd)
            if (
                {"owner", "name"} <= bound_fields
                and fields.get("owner")
                and fields.get("name")
                and not fields["owner"].startswith("@")
                and not fields["name"].startswith("@")
                and not _dynamic_shell_value(fields["owner"] + fields["name"])
            ):
                return True
            return _graphql_node_target(tokens, cwd) is not None
        return False
    if group == "repo" and action == "list":
        candidates = _positional_candidates(tokens, group, action)
        return bool(candidates and _valid_literal_owner(candidates[0]))
    if group == "repo" and action == "create":
        candidates = _positional_candidates(tokens, group, action)
        if candidates and "/" in candidates[0] and not _dynamic_shell_value(candidates[0]):
            owner, sep, name = _normalize_repo(candidates[0]).partition("/")
            return bool(
                sep and _valid_literal_owner(owner) and _valid_literal_repo_name(name)
            )
        return False
    target = _immediate_target(tokens, group, action)
    if group == "repo" and target and "/" in target:
        return not _dynamic_shell_value(target)
    return bool(
        target
        and re.search(r"https?://[^/]+/[^/]+/[^/]+/", target)
        and not _dynamic_shell_value(target)
    )


def _repo_and_target(
    tokens: list[str], cwd: str | None, *, kind: str = "unknown"
) -> tuple[str, str, str]:
    explicit_repo = _flag_value(tokens, "--repo", "-R")
    if _dynamic_shell_value(explicit_repo):
        return (
            "unknown-dynamic-repo",
            "dynamic:repository",
            "dynamic GitHub repository target",
        )
    repo = _normalize_repo(explicit_repo) if explicit_repo else _repo_from_cwd(cwd)
    group = tokens[1] if len(tokens) > 1 else "unknown"
    action = tokens[2] if len(tokens) > 2 else ""

    if group == "api":
        endpoint = _api_endpoint(tokens)
        if _dynamic_api_endpoint(endpoint):
            return repo, "dynamic:api", f"{repo}:dynamic API target"
        if endpoint == "graphql":
            return _graphql_target(tokens, cwd, repo)
        normalized_endpoint = endpoint.split("?", 1)[0].strip("/") or "unknown"
        match = re.search(
            r"repos/([^/]+/[^/]+)/(pulls|issues)/(\d+)", normalized_endpoint
        )
        if match:
            repo, resource, number = match.groups()
            object_kind = "pull" if resource == "pulls" else "issue-or-pull"
            return repo, f"{object_kind}:number:{number}", f"{repo}#{number}"
        comment_match = re.search(
            r"repos/([^/]+/[^/]+)/(pulls|issues)/comments/(\d+)", normalized_endpoint
        )
        if comment_match:
            repo, resource, comment_id = comment_match.groups()
            comment_kind = "review" if resource == "pulls" else "issue"
            return (
                repo,
                f"{comment_kind}-comment:id:{comment_id}",
                f"{repo}:{resource}/comments/{comment_id}",
            )
        job_match = re.search(
            r"(?:^|/)repos/([^/]+/[^/]+)/actions/jobs/(\d+)(?:/(?:logs|rerun))?$",
            normalized_endpoint,
        )
        if job_match:
            repo, job_id = job_match.groups()
            return repo, f"run:job:{_target_digest(job_id)}", f"{repo}:run:job:{job_id}"
        run_match = re.search(
            r"(?:^|/)repos/([^/]+/[^/]+)/actions/runs/(\d+)"
            r"(?:/(?:approvals|attempts/\d+(?:/(?:jobs|logs))?|cancel|force-cancel|jobs|logs|pending_deployments|rerun|rerun-failed-jobs|timing))?$",
            normalized_endpoint,
        )
        if run_match:
            repo, run_id = run_match.groups()
            return repo, f"run:{_target_digest(run_id)}", f"{repo}:run:{run_id}"
        if kind == "read":
            runs_list_match = re.search(
                r"(?:^|/)repos/([^/]+/[^/]+)/actions/runs$", normalized_endpoint
            )
            if runs_list_match:
                repo = runs_list_match.group(1)
                return repo, "run:list", f"{repo}:run:list"
            workflows_list_match = re.search(
                r"(?:^|/)repos/([^/]+/[^/]+)/actions/workflows$", normalized_endpoint
            )
            if workflows_list_match:
                repo = workflows_list_match.group(1)
                return repo, "workflow:list", f"{repo}:workflow:list"
            workflow_runs_match = re.search(
                r"(?:^|/)repos/([^/]+/[^/]+)/actions/workflows/([^/]+)/runs$",
                normalized_endpoint,
            )
            if workflow_runs_match:
                repo, workflow_id = workflow_runs_match.groups()
                return (
                    repo,
                    f"workflow-runs:{_target_digest(workflow_id)}",
                    f"{repo}:workflow:{workflow_id}:runs",
                )
            workflow_match = re.search(
                r"(?:^|/)repos/([^/]+/[^/]+)/actions/workflows/([^/]+)$",
                normalized_endpoint,
            )
            if workflow_match:
                repo, workflow_id = workflow_match.groups()
                return (
                    repo,
                    f"workflow:{_target_digest(workflow_id)}",
                    f"{repo}:workflow:{workflow_id}",
                )
        elif kind == "write":
            workflow_write_match = re.search(
                r"(?:^|/)repos/([^/]+/[^/]+)/actions/workflows/([^/]+)/(?:dispatches|enable|disable)$",
                normalized_endpoint,
            )
            if workflow_write_match:
                repo, workflow_id = workflow_write_match.groups()
                return (
                    repo,
                    f"workflow:{_target_digest(workflow_id)}",
                    f"{repo}:workflow:{workflow_id}",
                )
        git_ref_match = re.search(
            r"(?:^|/)repos/([^/]+/[^/]+)/git/refs?/(.+)$", normalized_endpoint
        )
        if not git_ref_match and kind == "read":
            git_ref_match = re.search(
                r"(?:^|/)repos/([^/]+/[^/]+)/git/matching-refs/(.+)$",
                normalized_endpoint,
            )
        if git_ref_match:
            repo, git_ref = git_ref_match.groups()
            return (
                repo,
                f"git-ref:{_target_digest(git_ref)}",
                f"{repo}:git/ref/{git_ref}",
            )
        org_repos_match = _ORG_OR_USER_REPOS_ENDPOINT.fullmatch(normalized_endpoint)
        if org_repos_match:
            namespace, owner = org_repos_match.groups()
            if _valid_literal_owner(owner):
                if kind == "read":
                    return owner, "repo:list", f"{owner}:repo:list"
                if kind == "write" and namespace == "orgs":
                    repo_name, name_ok = _api_create_repo_name(tokens)
                    if not name_ok:
                        return owner, "dynamic:repo", f"{owner}:repo:dynamic target"
                    if repo_name is not None:
                        full_repo = f"{owner}/{repo_name}"
                        return full_repo, "repo:create", f"{full_repo}:repo:create"
                    return owner, "repo:create", f"{owner}:repo:create"
        if normalized_endpoint == "user/repos" and kind == "write":
            return "unknown-repo", "repo:create", "unknown-repo:repo:create"
        exact_repo_match = _EXACT_REPO_ENDPOINT.fullmatch(normalized_endpoint)
        if exact_repo_match:
            exact_repo = exact_repo_match.group(1)
            owner, _, name = exact_repo.partition("/")
            if _valid_literal_owner(owner) and _valid_literal_repo_name(name):
                return exact_repo, "repo", f"{exact_repo}:repo"
        collection_match = re.search(
            r"(?:^|/)repos/([^/]+/[^/]+)/(pulls|issues)$", normalized_endpoint
        )
        if collection_match and kind in {"read", "write"}:
            repo, resource = collection_match.groups()
            collection_group = "pr" if resource == "pulls" else "issue"
            collection_action = "list" if kind == "read" else "create"
            return (
                repo,
                f"{collection_group}:{collection_action}",
                f"{repo}:{collection_group}:{collection_action}",
            )
        if kind == "read":
            collaborators_list_match = re.search(
                r"(?:^|/)repos/([^/$`{}:]+/[^/$`{}:]+)/collaborators$",
                normalized_endpoint,
            )
            if collaborators_list_match and _valid_literal_repo(
                collaborators_list_match.group(1)
            ):
                repo = collaborators_list_match.group(1)
                return repo, "collaborators:list", f"{repo}:collaborators:list"
            invitations_list_match = re.search(
                r"(?:^|/)repos/([^/$`{}:]+/[^/$`{}:]+)/invitations$",
                normalized_endpoint,
            )
            if invitations_list_match and _valid_literal_repo(
                invitations_list_match.group(1)
            ):
                repo = invitations_list_match.group(1)
                return repo, "invitations:list", f"{repo}:invitations:list"
        collaborator_pattern = (
            r"(?:^|/)repos/([^/$`{}:]+/[^/$`{}:]+)/collaborators/([^/$`{}:]+)(?:/permission)?$"
            if kind == "read"
            else r"(?:^|/)repos/([^/$`{}:]+/[^/$`{}:]+)/collaborators/([^/$`{}:]+)$"
        )
        collaborator_match = re.search(collaborator_pattern, normalized_endpoint)
        if collaborator_match:
            collab_repo, username = collaborator_match.groups()
            if _valid_literal_repo(collab_repo) and _valid_literal_username(username):
                return (
                    collab_repo,
                    f"collaborator:{_target_digest(username.lower())}",
                    f"{collab_repo}:collaborator:{username}",
                )
        invitation_match = re.search(
            r"(?:^|/)repos/([^/$`{}:]+/[^/$`{}:]+)/invitations/(\d+)$",
            normalized_endpoint,
        )
        if invitation_match and _valid_literal_repo(invitation_match.group(1)):
            invite_repo, invitation_id = invitation_match.groups()
            return (
                invite_repo,
                f"invitation:id:{invitation_id}",
                f"{invite_repo}:invitation:{invitation_id}",
            )
        repo_match = re.search(r"repos/([^/]+/[^/]+)", normalized_endpoint)
        if repo_match:
            repo = repo_match.group(1)
        category_match = re.search(r"repos/[^/]+/[^/]+/([^/]+)", normalized_endpoint)
        category = category_match.group(1) if category_match else "api"
        return (
            repo,
            f"api:{_target_digest(normalized_endpoint)}",
            f"{repo}:api:{category}",
        )

    if group == "repo" and action == "list":
        candidates = _positional_candidates(tokens, group, action)
        if candidates:
            if _dynamic_shell_value(candidates[0]):
                return (
                    "unknown-dynamic-repo",
                    "dynamic:repo",
                    "unknown-dynamic-repo:repo:dynamic target",
                )
            if _valid_literal_owner(candidates[0]):
                owner = candidates[0]
                return owner, "repo:list", f"{owner}:repo:list"
        return "unknown-repo", "repo:list", "unknown-repo:repo:list"
    if group == "repo" and action == "create":
        candidates = _positional_candidates(tokens, group, action)
        if candidates:
            candidate = candidates[0]
            if _dynamic_shell_value(candidate):
                return (
                    "unknown-dynamic-repo",
                    "dynamic:repo",
                    "unknown-dynamic-repo:repo:dynamic target",
                )
            if "/" in candidate:
                full_repo = _normalize_repo(candidate)
                owner, sep, name = full_repo.partition("/")
                if sep and _valid_literal_owner(owner) and _valid_literal_repo_name(name):
                    return full_repo, "repo:create", f"{full_repo}:repo:create"
        return "unknown-repo", "repo:create", "unknown-repo:repo:create"
    if group == "run" and action == "list":
        workflow_filter = _flag_value(tokens, "--workflow", "-w")
        if workflow_filter:
            if _dynamic_shell_value(workflow_filter):
                return repo, "dynamic:workflow", f"{repo}:workflow:dynamic target"
            return (
                repo,
                f"workflow-runs:{_target_digest(workflow_filter)}",
                f"{repo}:workflow:{workflow_filter}:runs",
            )
    target = _immediate_target(tokens, group, action)
    if _dynamic_shell_value(target):
        return repo, f"dynamic:{group}", f"{repo}:{group}:dynamic target"
    if group == "repo" and target and "/" in target:
        repo = _normalize_repo(target)
        return repo, "repo", f"{repo}:repo"
    if target and group == "run" and target.startswith("job:"):
        job_id = target.removeprefix("job:")
        return repo, f"run:job:{_target_digest(job_id)}", f"{repo}:run:job:{job_id}"
    if target and group in {"pr", "issue"}:
        url_match = re.search(r"github\.com/([^/]+/[^/]+)/(pull|issues)/(\d+)", target)
        if url_match:
            repo, url_kind, target = url_match.groups()
            object_kind = "pull" if url_kind == "pull" else "issue"
        else:
            object_kind = "pull" if group == "pr" else "issue"
        if re.fullmatch(r"\d+", target):
            return repo, f"{object_kind}:number:{target}", f"{repo}#{target}"
    if target:
        label = f"{repo}:{group}"
        if group not in {"secret", "variable"}:
            label = f"{label}:{target}"
        return repo, f"{group}:{_target_digest(target)}", label
    return (
        repo,
        f"{group}:{action or 'unknown'}",
        f"{repo}:{group}:{action or 'unknown'}",
    )


def classify_gh_operations(command: str, cwd: str) -> list[GhOperation]:
    operations: list[GhOperation] = []
    ambient_environment = {
        name: os.environ[name] for name in ("GH_HOST", "GH_REPO") if name in os.environ
    }
    initial_context = _ExecutionContext(
        environment=ambient_environment,
        working_directory=os.path.abspath(cwd),
    )
    for tokens, read_eligible, context in _segments_containing_gh(
        command, initial=initial_context
    ):
        if len(tokens) < 2:
            continue
        group = tokens[1]
        action = tokens[2] if len(tokens) > 2 else ""
        if _is_gh_help_request(tokens, group, action):
            continue
        operation_cwd = context.working_directory
        if (
            context.repository_scope_changed
            and "GH_REPO" not in context.environment
            and not _has_explicit_repository_scope(tokens, operation_cwd)
        ):
            tokens = [*tokens, "--repo", WRAPPER_CWD_SENTINEL]
        if group == "api":
            kind = _api_kind(tokens, operation_cwd)
        elif group == "repo" and action == "set-default" and "--view" in tokens[3:]:
            # gh repo set-default --view only prints the pinned repository,
            # and the shared conventions prescribe it as a read-only probe.
            kind = "read"
        elif action in WRITE_ACTIONS.get(group, set()):
            kind = "write"
        elif action in READ_ACTIONS.get(group, set()):
            kind = "read"
        else:
            kind = "unknown"
        dynamic_scope = _operation_has_dynamic_scope(tokens)
        repo, target, label = _repo_and_target(tokens, operation_cwd, kind=kind)
        hostname = _flag_value(tokens, "--hostname") or os.environ.get(
            "GH_HOST", "github.com"
        )
        normalized_host = hostname.strip().lower() or "unknown-host"
        repo_key = f"github:{normalized_host}:{repo}"
        explicit_scope = _has_explicit_repository_scope(tokens, operation_cwd)
        operations.append(
            GhOperation(
                kind=kind,
                workflow_key=f"{repo_key}:{target}",
                workflow_label=label,
                repo_key=repo_key,
                summary=f"gh {group} {action}".strip(),
                read_eligible=(
                    kind == "read"
                    and read_eligible
                    and explicit_scope
                    and not (group == "api" and (
                        any(value.upper() == "HEAD" for value in _flag_values(tokens, "--method", "-X"))
                        or "--silent" in tokens or "--silent=true" in tokens
                    ))
                    and not dynamic_scope
                    and _target_resolution(f"{repo_key}:{target}", label)
                    == "tracked_target"
                    and not _dynamic_shell_value(hostname)
                ),
                created_comment_kind=(
                    _created_comment_kind(tokens, group, action)
                    if kind == "write"
                    else ""
                ),
                workflow_dispatch=(
                    _is_workflow_dispatch(tokens, group, action, target)
                    if kind == "write"
                    else False
                ),
            )
        )
    return operations


def _is_workflow_dispatch(
    tokens: list[str], group: str, action: str, target: str
) -> bool:
    if re.fullmatch(r"workflow:[0-9a-f]{20}", target) is None:
        return False
    if group == "workflow" and action == "run":
        return True
    if group != "api":
        return False
    endpoint = _api_endpoint(tokens).split("?", 1)[0].strip("/")
    return (
        re.search(
            r"(?:^|/)repos/[^/]+/[^/]+/actions/workflows/[^/]+/dispatches$",
            endpoint,
        )
        is not None
    )


def _created_comment_kind(tokens: list[str], group: str, action: str) -> str:
    """Return "issue" or "review" when the write creates one comment."""
    if group in {"pr", "issue"} and action == "comment":
        return "issue"
    if group != "api":
        return ""
    endpoint = _api_endpoint(tokens).split("?", 1)[0].rstrip("/")
    if re.search(r"repos/[^/]+/[^/]+/issues/\d+/comments$", endpoint):
        return "issue"
    if re.search(r"repos/[^/]+/[^/]+/pulls/\d+/comments(?:/\d+/replies)?$", endpoint):
        return "review"
    return ""


_COMMENT_ANCHORS = {
    "issue": re.compile(r"#issuecomment-(\d+)"),
    "review": re.compile(r"#discussion_r(\d+)"),
}


def _antigravity_fallback_readback_keys(operation: GhOperation) -> str:
    """Repo- and kind-scoped fallback readback token for Antigravity hooks.

    Antigravity's hook payloads omit ``tool_response`` entirely, and backgrounded
    commands may never emit a ``PostToolUse`` completion event. Recording this
    token lets a subsequent exact view/GET readback clear the pending write
    without weakening ``GH-WRITE-READBACK-001`` or allowing list reads to clear
    unverified creation writes.
    """
    if operation.created_comment_kind:
        return f"{operation.repo_key}:{operation.created_comment_kind}-comment:any"
    create_group = _creation_group(operation)
    if create_group is not None:
        target_kind = (
            "pull"
            if create_group == "pr"
            else "repo"
            if create_group == "repo"
            else "issue"
        )
        return f"{operation.repo_key}:{target_kind}:any"
    return ""


def _pre_write_readback_keys(
    operation: GhOperation, *, agent: str = ""
) -> str | None:
    keys: list[str] = []
    static_keys = _static_workflow_readback_keys(operation)
    if static_keys:
        keys.extend(static_keys.split())
    if agent == "antigravity":
        fallback = _antigravity_fallback_readback_keys(operation)
        if fallback and fallback not in keys:
            keys.append(fallback)
    return " ".join(keys) if keys else None


def _created_comment_readback_keys(
    payload: dict[str, Any], operation: GhOperation, *, agent: str = ""
) -> str:
    """Key of the comment or created object a successful write produced.

    The prescribed readback of a new comment is the endpoint of the comment itself
    (issues/comments/{id} or pulls/comments/{id}), which carries no issue or
    pull number, so it can only be matched to the pending write through the
    id the write returned. Check the html_url anchor and the top-level
    "id" field, then a bare integer (such as --jq .id output). Ambiguous
    responses yield nothing rather than a guess.

    Antigravity's PostToolUse hook contract omits ``tool_response`` entirely, so
    neither comment IDs nor newly created PR/issue numbers can be parsed from
    its hook payload. For Antigravity when ``tool_response`` is absent, record
    a repo- and kind-scoped fallback token (``:any``) consumed at most once per
    subsequent matching readback command.
    """
    kind = operation.created_comment_kind
    if kind:
        text = _bounded_tool_response_text(payload).replace("\\/", "/")
        output = text.partition("\nOutput:\n")[2] or text
        output = output.strip()
        try:
            document = json.loads(output)
        except json.JSONDecodeError:
            document = None
        if isinstance(document, dict):
            # Only top-level fields identify the newly created comment.
            ids = {str(document["id"])} if str(document.get("id", "")).isdigit() else set()
            for field in ("html_url", "url"):
                ids.update(_COMMENT_ANCHORS[kind].findall(str(document.get(field, ""))))
        elif output.isdigit():
            ids = {output}
        else:
            ids = set(_COMMENT_ANCHORS[kind].findall(output))
        comment_id = next(iter(ids)) if len(ids) == 1 else ""
        if comment_id:
            return f"{operation.repo_key}:{kind}-comment:id:{comment_id}"
        if agent == "antigravity" and payload.get("tool_response") is None:
            return _antigravity_fallback_readback_keys(operation)
        return ""
    create_group = _creation_group(operation)
    if (
        create_group is not None
        and agent == "antigravity"
        and payload.get("tool_response") is None
    ):
        return _antigravity_fallback_readback_keys(operation)
    return _static_workflow_readback_keys(operation)


def _static_workflow_readback_keys(operation: GhOperation) -> str:
    if _EXACT_REPO_CREATE_KEY.match(operation.workflow_key) is not None:
        return f"{operation.repo_key}:repo"
    collaborator_match = _CONCRETE_COLLABORATOR_KEY.match(operation.workflow_key)
    if collaborator_match is not None:
        prefix = collaborator_match.group("prefix")
        return f"{prefix}:collaborators:list {prefix}:invitations:list"
    invitation_match = _CONCRETE_INVITATION_KEY.match(operation.workflow_key)
    if invitation_match is not None:
        prefix = invitation_match.group("prefix")
        return f"{prefix}:invitations:list"
    workflow_match = _CONCRETE_WORKFLOW_KEY.match(operation.workflow_key)
    if workflow_match is None:
        return ""
    prefix, digest = workflow_match.group("prefix", "digest")
    if operation.workflow_dispatch:
        return (
            f"{prefix}:workflow-runs:{digest} "
            f"{prefix}:run:list "
            f"{prefix}:run:any"
        )
    return f"{prefix}:workflow:list"


def _matches_fallback_readback(
    pending_repo_key: str, accepted_keys: set[str], read: GhOperation
) -> bool:
    if (
        f"{pending_repo_key}:repo:any" in accepted_keys
        and read.repo_key.startswith(f"{pending_repo_key}/")
        and read.workflow_key == f"{read.repo_key}:repo"
    ):
        return True
    if read.repo_key != pending_repo_key:
        return False
    read_keys = _equivalent_workflow_keys(read.workflow_key)
    for suffix, prefix in (
        ("issue-comment:any", "issue-comment:id:"),
        ("review-comment:any", "review-comment:id:"),
        ("pull:any", "pull:number:"),
        ("issue:any", "issue:number:"),
    ):
        if f"{pending_repo_key}:{suffix}" in accepted_keys and any(
            key.startswith(f"{pending_repo_key}:{prefix}") for key in read_keys
        ):
            return True
    if (
        f"{pending_repo_key}:run:any" in accepted_keys
        and _CONCRETE_RUN_KEY.match(read.workflow_key) is not None
    ):
        return True
    return False


def _creation_group(operation: GhOperation) -> str | None:
    for group in ("pr", "issue"):
        if (
            operation.workflow_key == f"{operation.repo_key}:{group}:create"
            and (
                operation.summary == f"gh {group} create"
                or operation.summary.startswith("gh api")
            )
        ):
            return group
    if (
        operation.workflow_key == f"{operation.repo_key}:repo:create"
        and operation.summary.startswith("gh api")
        and operation.repo_key.startswith("github:")
    ):
        host_and_repo = operation.repo_key.removeprefix("github:")
        if ":" in host_and_repo:
            _, owner = host_and_repo.rsplit(":", 1)
            if _valid_literal_owner(owner):
                return "repo"
    return None


def _creation_preflight(read: GhOperation) -> GhOperation | None:
    for group in ("pr", "issue", "repo"):
        suffix = f":{group}:list"
        if (
            read.workflow_key != f"{read.repo_key}:{group}:list"
            or not read.workflow_label.endswith(suffix)
        ):
            continue
        return GhOperation(
            kind="read",
            workflow_key=f"{read.repo_key}:{group}:create",
            workflow_label=f"{read.workflow_label.removesuffix(suffix)}:{group}:create",
            repo_key=read.repo_key,
            summary=read.summary,
            read_eligible=True,
        )
    return None


def _bounded_tool_response_text(payload: dict[str, Any]) -> str:
    """Return a bounded transient view of tool output; never persist it."""
    stack: list[tuple[Any, int]] = [(payload.get("tool_response"), 0)]
    fragments: list[str] = []
    remaining = MAX_TOOL_RESPONSE_SCAN_CHARS
    visited = 0
    while stack and remaining > 0 and visited < 128:
        value, depth = stack.pop()
        visited += 1
        if isinstance(value, str):
            fragment = value[:remaining]
            fragments.append(fragment)
            remaining -= len(fragment)
        elif depth < 4 and isinstance(value, dict):
            for index, item in enumerate(value.values()):
                if index >= 64:
                    break
                stack.append((item, depth + 1))
        elif depth < 4 and isinstance(value, list):
            stack.extend((item, depth + 1) for item in reversed(value[:64]))
    return "\n".join(fragments)


def _created_repo_name_from_text(text: str, host: str, expected_owner: str) -> str:
    """Return one created repository name under expected_owner, or empty string."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            document = json.loads(stripped)
        except json.JSONDecodeError:
            document = None
        if isinstance(document, dict):
            full_name = document.get("full_name")
            if isinstance(full_name, str) and "/" in full_name:
                owner, name = full_name.split("/", 1)
                if owner.lower() == expected_owner.lower() and _valid_literal_repo_name(
                    name
                ):
                    return name
    full_names = {
        (owner.lower(), name)
        for owner, name in re.findall(
            r'"full_name"\s*:\s*"([^/\s"<>]+)/([^/\s"<>]+)"', text
        )
        if owner.lower() == expected_owner.lower() and _valid_literal_repo_name(name)
    }
    if len(full_names) == 1:
        return next(iter(full_names))[1]
    if not full_names:
        html_matches = {
            name
            for url_host, owner, name in re.findall(
                r"https?://([^/\s\"'<>]+)/([^/\s\"'<>]+)/([^/\s\"'<>/?#]+)"
                r"(?=$|[\s\"'<>])",
                text,
                flags=re.I,
            )
            if url_host.lower() == host.lower()
            and owner.lower() == expected_owner.lower()
            and _valid_literal_repo_name(name)
        }
        if len(html_matches) == 1:
            return next(iter(html_matches))
    return ""


def _created_target_from_response(
    payload: dict[str, Any], operation: GhOperation
) -> GhOperation | None:
    group = _creation_group(operation)
    if group is None or not operation.repo_key.startswith("github:"):
        return None
    host_and_repo = operation.repo_key.removeprefix("github:")
    if ":" not in host_and_repo:
        return None
    host, repo = host_and_repo.rsplit(":", 1)
    if _dynamic_shell_value(host) or _dynamic_shell_value(repo):
        return None
    if group == "repo":
        if not _valid_literal_owner(repo):
            return None
        text = _bounded_tool_response_text(payload).replace("\\/", "/")
        created_name = _created_repo_name_from_text(text, host, repo)
        if not created_name:
            return None
        created_repo = f"{repo}/{created_name}"
        created_repo_key = f"github:{host}:{created_repo}"
        return GhOperation(
            kind="write",
            workflow_key=f"{created_repo_key}:repo",
            workflow_label=f"{created_repo}:repo",
            repo_key=created_repo_key,
            summary=operation.summary,
        )
    if "/" not in repo:
        return None

    expected_resource = "pull" if group == "pr" else "issues"
    expected_owner, expected_name = repo.lower().split("/", 1)
    text = _bounded_tool_response_text(payload).replace("\\/", "/")
    urls = {
        (url_host.lower(), owner.lower(), name.lower(), resource.lower(), number)
        for url_host, owner, name, resource, number in re.findall(
            r"https?://([^/\s\"'<>]+)/([^/\s\"'<>]+)/([^/\s\"'<>]+)"
            r"/(pull|issues)/(\d+)(?=$|[/?#\s\"'<>])",
            text,
            flags=re.I,
        )
    }
    matching_urls = {
        candidate_number
        for url_host, owner, name, resource, candidate_number in urls
        if (
            url_host == host.lower()
            and (owner, name) == (expected_owner, expected_name)
            and resource == expected_resource
        )
    }
    number = ""
    if len(matching_urls) == 1:
        number = next(iter(matching_urls))
    elif not matching_urls and operation.summary.startswith("gh api"):
        expected_api_resource = "pulls" if group == "pr" else "issues"
        api_urls = {
            candidate_number
            for url_host, owner, name, resource, candidate_number in re.findall(
                r"https?://api\.([^/\s\"'<>]+)/repos/([^/\s\"'<>]+)/([^/\s\"'<>]+)"
                r"/(pulls|issues)/(\d+)(?=$|[/?#\s\"'<>])",
                text,
                flags=re.I,
            )
            if (
                resource.lower() == expected_api_resource
                and url_host.lower() == host.lower()
                and (owner.lower(), name.lower()) == (expected_owner, expected_name)
            )
        }
        if len(api_urls) == 1:
            number = next(iter(api_urls))
        else:
            numbers = set(re.findall(r'"number"\s*:\s*(\d+)', text))
            if len(numbers) == 1:
                number = next(iter(numbers))
            elif re.fullmatch(r"\s*\d+\s*", text or " "):
                number = text.strip()
    if not number:
        return None
    object_kind = "pull" if group == "pr" else "issue"
    return GhOperation(
        kind="write",
        workflow_key=f"{operation.repo_key}:{object_kind}:number:{number}",
        workflow_label=f"{repo}#{number}",
        repo_key=operation.repo_key,
        summary=operation.summary,
    )


_NUMBERED_TARGET_KEY = re.compile(
    r"^(?P<prefix>.*):(?P<kind>pull|issue|issue-or-pull):number:(?P<number>\d+)$"
)
_CONCRETE_RUN_KEY = re.compile(r"^(?P<prefix>github:[^:]+:[^:]+):run:[0-9a-f]{20}$")
_CONCRETE_WORKFLOW_KEY = re.compile(
    r"^(?P<prefix>github:[^:]+:[^:]+):workflow:(?P<digest>[0-9a-f]{20})$"
)
_CONCRETE_COLLABORATOR_KEY = re.compile(
    r"^(?P<prefix>github:[^:]+:[^:]+):collaborator:[0-9a-f]{20}$"
)
_CONCRETE_INVITATION_KEY = re.compile(
    r"^(?P<prefix>github:[^:]+:[^:]+):invitation:id:\d+$"
)


def _equivalent_workflow_keys(workflow_key: str) -> tuple[str, ...]:
    """Keys whose read satisfies a live-state or readback check for this key.

    The REST issues/{n} family cannot tell whether #n is an issue or a
    pull request, so it is keyed issue-or-pull. A GitHub number belongs to
    exactly one of the two, so a read of either concrete kind proves the state
    of an issue-or-pull write, and a read through the ambiguous family
    proves either concrete kind. pull and issue stay distinct from each
    other, while the shared conventions prescribe issues/{n}/comments for PR
    discussion comments, and without this equivalence no prescribed read could
    ever credit that write.
    """
    match = _NUMBERED_TARGET_KEY.match(workflow_key)
    if match is None:
        return (workflow_key,)
    prefix, kind, number = match.group("prefix", "kind", "number")
    kinds = (
        ("issue-or-pull", "pull", "issue")
        if kind == "issue-or-pull"
        else (kind, "issue-or-pull")
    )
    return tuple(f"{prefix}:{item}:number:{number}" for item in kinds)


def _preflight_seen(
    connection: sqlite3.Connection,
    session_id: str,
    turn_id: str,
    workflow_key: str,
    *,
    workflow_dispatch: bool = False,
) -> bool:
    for key in _equivalent_workflow_keys(workflow_key):
        row = _activity(connection, session_id, turn_id, key)
        if row is not None and row["preflight_seen"]:
            return True
    repo_create_match = _EXACT_REPO_CREATE_KEY.match(workflow_key)
    if repo_create_match is not None:
        owner_create_key = (
            f"{repo_create_match.group('host_prefix')}:"
            f"{repo_create_match.group('owner')}:repo:create"
        )
        row = _activity(connection, session_id, turn_id, owner_create_key)
        if row is not None and row["preflight_seen"]:
            return True
    collaborator_match = _CONCRETE_COLLABORATOR_KEY.match(workflow_key)
    if collaborator_match is not None:
        list_key = f"{collaborator_match.group('prefix')}:collaborators:list"
        row = _activity(connection, session_id, turn_id, list_key)
        if row is not None and row["preflight_seen"]:
            return True
    invitation_match = _CONCRETE_INVITATION_KEY.match(workflow_key)
    if invitation_match is not None:
        list_key = f"{invitation_match.group('prefix')}:invitations:list"
        row = _activity(connection, session_id, turn_id, list_key)
        if row is not None and row["preflight_seen"]:
            return True
    workflow_match = _CONCRETE_WORKFLOW_KEY.match(workflow_key)
    if workflow_match is not None:
        prefix, digest = workflow_match.group("prefix", "digest")
        candidate_keys = [f"{prefix}:workflow:list"]
        if workflow_dispatch:
            candidate_keys.extend(
                (f"{prefix}:workflow-runs:{digest}", f"{prefix}:run:list")
            )
        for key in candidate_keys:
            row = _activity(connection, session_id, turn_id, key)
            if row is not None and row["preflight_seen"]:
                return True
    return False


def _activity(
    connection: sqlite3.Connection,
    session_id: str,
    turn_id: str,
    workflow_key: str,
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT * FROM hook_activity
        WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
        """,
        (session_id, turn_id, workflow_key),
    ).fetchone()


def _consume_preflight_aliases(
    connection: sqlite3.Connection,
    session_id: str,
    turn_id: str,
    operation: GhOperation,
) -> None:
    keys_to_clear = list(_equivalent_workflow_keys(operation.workflow_key))
    workflow_match = _CONCRETE_WORKFLOW_KEY.match(operation.workflow_key)
    if workflow_match:
        prefix, digest = workflow_match.group("prefix", "digest")
        keys_to_clear.append(f"{prefix}:workflow:list")
        if operation.workflow_dispatch:
            keys_to_clear.extend((f"{prefix}:workflow-runs:{digest}", f"{prefix}:run:list"))
    match = _EXACT_REPO_CREATE_KEY.match(operation.workflow_key)
    if match is not None:
        keys_to_clear.append(
            f"{match.group('host_prefix')}:{match.group('owner')}:repo:create"
        )
    collaborator_match = _CONCRETE_COLLABORATOR_KEY.match(operation.workflow_key)
    if collaborator_match is not None:
        keys_to_clear.append(f"{collaborator_match.group('prefix')}:collaborators:list")
    invitation_match = _CONCRETE_INVITATION_KEY.match(operation.workflow_key)
    if invitation_match is not None:
        keys_to_clear.append(f"{invitation_match.group('prefix')}:invitations:list")
    now = isoformat(utc_now())
    for key in keys_to_clear:
        connection.execute(
            """
            UPDATE hook_activity
            SET preflight_seen = 0, updated_at = ?
            WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
            """,
            (now, session_id, turn_id, key),
        )


def _upsert_activity(
    connection: sqlite3.Connection,
    *,
    session_id: str,
    turn_id: str,
    operation: GhOperation,
    preflight_seen: int | None = None,
    pending_write: int | None = None,
    pending_summary: str | None = None,
    readback_keys: str | None = None,
) -> None:
    now = isoformat(utc_now())
    with _write_transaction(connection):
        connection.execute(
            """
            INSERT INTO hook_activity (
                session_id, turn_id, workflow_key, workflow_label, repo_key,
                preflight_seen, pending_write, pending_summary, readback_keys,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, turn_id, workflow_key) DO UPDATE SET
                workflow_label = excluded.workflow_label,
                repo_key = excluded.repo_key,
                preflight_seen = CASE WHEN ? IS NULL THEN hook_activity.preflight_seen ELSE ? END,
                pending_write = CASE WHEN ? IS NULL THEN hook_activity.pending_write ELSE ? END,
                pending_count = CASE WHEN ? = 0 THEN 0 ELSE hook_activity.pending_count END,
                pending_summary = CASE WHEN ? IS NULL THEN hook_activity.pending_summary ELSE ? END,
                readback_keys = CASE WHEN ? IS NULL THEN hook_activity.readback_keys ELSE ? END,
                updated_at = excluded.updated_at
            """,
            (
                session_id,
                turn_id,
                operation.workflow_key,
                operation.workflow_label,
                operation.repo_key,
                preflight_seen or 0,
                pending_write or 0,
                pending_summary or "",
                readback_keys or "",
                now,
                preflight_seen,
                preflight_seen,
                pending_write,
                pending_write,
                pending_write,
                pending_summary,
                pending_summary,
                readback_keys,
                readback_keys,
            ),
        )


def _increment_create_attempt(
    connection: sqlite3.Connection,
    *,
    session_id: str,
    turn_id: str,
    operation: GhOperation,
    readback_keys: str | None = None,
) -> None:
    row = _activity(connection, session_id, turn_id, operation.workflow_key)
    pending_count = (
        int(row["pending_count"]) if (row is not None and row["pending_write"]) else 0
    )
    if row is not None and row["pending_write"] and pending_count == 0:
        # Rows created by an older runner predate pending_count. Treat a
        # pending legacy create as one outstanding attempt before adding this
        # one, so mixed-version operation cannot erase it.
        pending_count = 1
    _upsert_activity(
        connection,
        session_id=session_id,
        turn_id=turn_id,
        operation=operation,
        preflight_seen=0,
        pending_write=1,
        pending_summary=operation.summary,
        readback_keys=readback_keys,
    )
    connection.execute(
        """
        UPDATE hook_activity
        SET pending_count = ?, updated_at = ?
        WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
        """,
        (
            pending_count + 1,
            isoformat(utc_now()),
            session_id,
            turn_id,
            operation.workflow_key,
        ),
    )


def _consume_create_attempt(
    connection: sqlite3.Connection,
    *,
    session_id: str,
    turn_id: str,
    operation: GhOperation,
) -> None:
    row = _activity(connection, session_id, turn_id, operation.workflow_key)
    if row is None or not row["pending_write"]:
        return
    pending_count = int(row["pending_count"])
    if pending_count <= 0:
        pending_count = 1
    if pending_count == 1:
        connection.execute(
            """
            DELETE FROM hook_activity
            WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
            """,
            (session_id, turn_id, operation.workflow_key),
        )
        return
    connection.execute(
        """
        UPDATE hook_activity
        SET pending_count = ?, preflight_seen = 0, updated_at = ?
        WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
        """,
        (
            pending_count - 1,
            isoformat(utc_now()),
            session_id,
            turn_id,
            operation.workflow_key,
        ),
    )


def _pending_for_turn(
    connection: sqlite3.Connection, session_id: str, turn_id: str
) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT * FROM hook_activity
        WHERE session_id = ? AND turn_id = ? AND pending_write = 1
        ORDER BY workflow_label
        """,
        (session_id, turn_id),
    ).fetchall()


def _pending_for_session(
    connection: sqlite3.Connection, session_id: str
) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT * FROM hook_activity
        WHERE session_id = ? AND pending_write = 1
        ORDER BY turn_id, workflow_label
        """,
        (session_id,),
    ).fetchall()


_OUTPUT_PAYLOAD_KEYS = {"stdout", "stderr", "output", "text", "body", "content"}
_ZERO_EXIT_LINE_RE = re.compile(
    r"(?im)^(?:process\s+)?(?:exited with code|exit code|exit_code)[=: ]+0\s*$"
)
_NONZERO_EXIT_LINE_RE = re.compile(
    r"(?im)^(?:process\s+)?(?:exited with code|exit code|exit_code)[=: ]+[1-9]\d*\s*$"
)


def _structured_failure(value: Any) -> bool:
    if isinstance(value, dict):
        has_zero_exit = False
        for key, item in value.items():
            normalized = key.replace("-", "_").lower()
            if normalized in {"interrupted", "is_interrupt", "iserror", "is_error"}:
                if item is True:
                    return True
            elif normalized in {"success", "ok"} and item is False:
                return True
            elif normalized in {"exit_code", "exitcode"}:
                try:
                    code = int(item)
                except (TypeError, ValueError):
                    return True
                if code != 0:
                    return True
                has_zero_exit = True
            elif normalized == "status" and str(item).lower() in {
                "cancelled",
                "error",
                "failed",
                "failure",
                "interrupted",
                "running",
                "in_progress",
                "pending",
            }:
                return True
            elif normalized == "error" and bool(item):
                return True
        for key, item in value.items():
            normalized = key.replace("-", "_").lower()
            if has_zero_exit and normalized in _OUTPUT_PAYLOAD_KEYS and isinstance(item, str):
                continue
            if _structured_failure(item):
                return True
        return False
    if isinstance(value, list):
        return any(_structured_failure(item) for item in value)
    if isinstance(value, str):
        stripped = value.strip()
        header = stripped.partition("\nOutput:")[0]
        if re.search(r"(?im)^Process running with session ID\b", header):
            return True
        if "\nOutput:\n" in stripped:
            header, _ = stripped.split("\nOutput:\n", 1)
            if _ZERO_EXIT_LINE_RE.search(header):
                return False
            return bool(_NONZERO_EXIT_LINE_RE.search(header))
        return bool(_NONZERO_EXIT_LINE_RE.search(stripped))
    return False


def _successful_response(payload: dict[str, Any], agent: str) -> bool:
    event = str(
        payload.get("hook_event_name") or payload.get("hookEventName") or ""
    )
    if event == "PostToolUseFailure":
        return False
    if agent == "antigravity":
        error = payload.get("error")
        exit_code = payload.get("exitCode") or payload.get("exit_code") or 0
        return not bool(error or exit_code)
    response = payload.get("tool_response")
    if response is None:
        return False
    if isinstance(response, dict):
        if agent == "codex" and response.get("session_id") and not (
            "exit_code" in response or "exitCode" in response
        ):
            return False
        if agent == "claude":
            # Native Bash reports success by event. Respect explicit failure
            # metadata without interpreting user-controlled stdout as status.
            response = {k: v for k, v in response.items() if k not in _OUTPUT_PAYLOAD_KEYS}
    top_level_outcome = {
        key: payload.get(key)
        for key in (
            "error",
            "exit_code",
            "exitCode",
            "interrupted",
            "is_error",
            "isError",
            "is_interrupt",
            "ok",
            "status",
            "success",
        )
        if key in payload
    }
    return not _structured_failure(
        {"top_level_outcome": top_level_outcome, "response": response}
    )


def _payload_context(payload: dict[str, Any]) -> tuple[str, str, str]:
    session_id = _runtime_id(
        "session",
        payload.get("session_id")
        or payload.get("conversationId")
        or "unknown-session",
    )
    workspaces = payload.get("workspacePaths")
    workspace_cwd = (
        workspaces[0] if isinstance(workspaces, list) and workspaces else None
    )
    cwd = str(payload.get("cwd") or workspace_cwd or os.getcwd())
    event = str(
        payload.get("hook_event_name")
        or payload.get("hookEventName")
        or ""
    )
    return session_id, cwd, event


def _execution_scope(payload: dict[str, Any]) -> str:
    agent_id = payload.get("agent_id")
    return _runtime_id("agent", agent_id) if agent_id else "root"


def _current_epoch_turn(connection: sqlite3.Connection, session_id: str) -> str:
    now = isoformat(utc_now())
    with _write_transaction(connection):
        connection.execute(
            """
            INSERT OR IGNORE INTO hook_sessions (session_id, epoch, updated_at)
            VALUES (?, 0, ?)
            """,
            (session_id, now),
        )
    row = connection.execute(
        "SELECT epoch FROM hook_sessions WHERE session_id = ?", (session_id,)
    ).fetchone()
    return f"epoch:{row['epoch']}"


def _advance_session_epoch(connection: sqlite3.Connection, session_id: str) -> None:
    now = isoformat(utc_now())
    with _write_transaction(connection):
        connection.execute(
            """
            INSERT INTO hook_sessions (session_id, epoch, updated_at)
            VALUES (?, 1, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                epoch = hook_sessions.epoch + 1,
                updated_at = excluded.updated_at
            """,
            (session_id, now),
        )


def _nonblank_string_id(raw: Any) -> str:
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped:
            return stripped
    return ""


def _nonnegative_int(raw: Any) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0:
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if 0 < len(stripped) <= 20 and stripped.isascii() and stripped.isdigit():
            return int(stripped)
    return None


def _tool_use_id(payload: dict[str, Any]) -> str:
    value = _nonblank_string_id(payload.get("tool_use_id"))
    if not value:
        tool_call = payload.get("toolCall")
        if isinstance(tool_call, dict):
            value = _nonblank_string_id(tool_call.get("id"))
    if not value and "stepIdx" in payload:
        step_idx = _nonnegative_int(payload["stepIdx"])
        if step_idx is not None:
            value = f"step-{step_idx}"
    return _runtime_id("tool", value) if value else ""


def _remember_tool_turn(
    connection: sqlite3.Connection,
    session_id: str,
    tool_use_id: str,
    turn_id: str,
) -> None:
    if not tool_use_id:
        return
    with _write_transaction(connection):
        connection.execute(
            """
            INSERT INTO hook_tools (session_id, tool_use_id, turn_id, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(session_id, tool_use_id) DO UPDATE SET
                turn_id = excluded.turn_id,
                updated_at = excluded.updated_at
            """,
            (session_id, tool_use_id, turn_id, isoformat(utc_now())),
        )


def _forget_tool(connection: sqlite3.Connection, payload: dict[str, Any]) -> None:
    session_id, _, _ = _payload_context(payload)
    tool_use_id = _tool_use_id(payload)
    if not tool_use_id:
        return
    with _write_transaction(connection):
        connection.execute(
            "DELETE FROM hook_tools WHERE session_id = ? AND tool_use_id = ?",
            (session_id, tool_use_id),
        )


def _turn_id(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    remember_tool: bool = False,
) -> str:
    session_id, _, event = _payload_context(payload)
    tool_use_id = _tool_use_id(payload)
    if tool_use_id and event in {"PostToolUse", "PostToolUseFailure"}:
        mapped = connection.execute(
            """
            SELECT turn_id FROM hook_tools
            WHERE session_id = ? AND tool_use_id = ?
            """,
            (session_id, tool_use_id),
        ).fetchone()
        if mapped:
            return str(mapped["turn_id"])

    if payload.get("turn_id"):
        base_turn_id = _runtime_id("turn", payload["turn_id"])
    elif payload.get("prompt_id"):
        base_turn_id = _runtime_id("prompt", payload["prompt_id"])
    else:
        base_turn_id = _current_epoch_turn(connection, session_id)
    turn_id = f"{_execution_scope(payload)}:{base_turn_id}"
    if remember_tool:
        _remember_tool_turn(connection, session_id, tool_use_id, turn_id)
    return turn_id


def _has_tool_mapping(connection: sqlite3.Connection, payload: dict[str, Any]) -> bool:
    session_id, _, _ = _payload_context(payload)
    tool_use_id = _tool_use_id(payload)
    if not tool_use_id:
        return False
    return (
        connection.execute(
            """
            SELECT 1 FROM hook_tools
            WHERE session_id = ? AND tool_use_id = ?
            """,
            (session_id, tool_use_id),
        ).fetchone()
        is not None
    )


def _completed_tool_event(
    connection: sqlite3.Connection, session_id: str, tool_use_id: str
) -> bool:
    if not tool_use_id:
        return False
    return (
        connection.execute(
            """
            SELECT 1 FROM hook_completed_tools
            WHERE session_id = ? AND tool_use_id = ?
            """,
            (session_id, tool_use_id),
        ).fetchone()
        is not None
    )


def _mark_tool_event_completed(
    connection: sqlite3.Connection, session_id: str, tool_use_id: str
) -> None:
    if not tool_use_id:
        return
    connection.execute(
        """
        INSERT INTO hook_completed_tools (session_id, tool_use_id, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(session_id, tool_use_id) DO UPDATE SET
            updated_at = excluded.updated_at
        """,
        (session_id, tool_use_id, isoformat(utc_now())),
    )


def _command_from_payload(payload: dict[str, Any]) -> str:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_call = payload.get("toolCall")
        if isinstance(tool_call, dict):
            tool_input = tool_call.get("args")
    if not isinstance(tool_input, dict):
        return ""
    return str(
        tool_input.get("command")
        or tool_input.get("cmd")
        or tool_input.get("CommandLine")
        or ""
    )


def _literal_git_push(arguments: list[_ShellWord]) -> bool:
    """Recognize common literal pushes, excluding dry runs and help requests."""
    if any(not word.literal for word in arguments):
        return False
    tokens = [word.value for word in arguments]
    index = 0
    global_values = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
    global_flags = {
        "-p", "-P", "--paginate", "--no-pager", "--bare",
        "--no-replace-objects", "--no-optional-locks", "--no-lazy-fetch",
        "--literal-pathspecs", "--glob-pathspecs", "--noglob-pathspecs",
        "--icase-pathspecs",
    }
    while index < len(tokens) and tokens[index] != "push":
        token = tokens[index]
        if token in global_values:
            index += 2
        elif token in global_flags or any(
            token.startswith(flag + "=") for flag in global_values if flag.startswith("--")
        ) or (token.startswith(("-C", "-c")) and len(token) > 2):
            index += 1
        else:
            return False
    if index == len(tokens):
        return False
    index += 1
    dry_run = False
    value_flags = {"--repo", "--receive-pack", "--exec", "--push-option", "--recurse-submodules", "-o"}
    boolean_flags = {
        "--all", "--branches", "--prune", "--mirror", "--tags", "--follow-tags",
        "--force", "--delete", "--set-upstream", "--thin", "--no-thin",
        "--atomic", "--no-atomic", "--porcelain", "--verbose", "--quiet",
        "--progress", "--no-verify", "--verify", "--ipv4", "--ipv6",
        "--force-if-includes", "--no-force-if-includes", "--no-force-with-lease",
        "--signed", "--no-signed", "--force-with-lease",
    }
    while index < len(tokens):
        token = tokens[index]
        if token == "--":
            break
        if token in {"--dry-run", "--no-dry-run"}:
            dry_run = token == "--dry-run"
        elif token in value_flags:
            index += 1
            if index == len(tokens):
                return False
        elif token in boolean_flags or any(
            token.startswith(flag + "=")
            for flag in value_flags | {"--signed", "--force-with-lease"}
            if flag.startswith("--")
        ) or (token.startswith("-o") and len(token) > 2):
            pass
        elif token.startswith("-") and not token.startswith("--") and set(token[1:]) <= set("nqvufd46"):
            dry_run = dry_run or "n" in token[1:]
        elif token.startswith("-"):
            return False
        index += 1
    return not dry_run


def _audit_shell_text(command: str) -> str | None:
    """Remove comments and simple heredoc data for audit recognition only.

    Delimiters must be plain identifiers or wholly quoted literal words. Skip
    unsupported/malformed heredocs rather than treating their data as commands.
    Expansions in unquoted heredoc bodies are deliberately outside audit coverage.
    """
    output: list[str] = []
    heredocs: list[tuple[str, bool]] = []
    quote = ""
    word_start = True
    index = 0
    while index < len(command):
        char = command[index]
        if char == "\\" and quote != "'" and index + 1 < len(command):
            escaped = command[index + 1]
            if escaped != "\n":
                output.extend((char, escaped))
                word_start = False
            index += 2
            continue
        if quote:
            output.append(char)
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
            word_start = False
        elif char == "#" and word_start:
            end = command.find("\n", index)
            index = len(command) if end < 0 else end
            continue
        elif command.startswith("<<", index):
            # Here-strings and composite/dynamic delimiter words are unsupported.
            match = re.match(
                r"<<(-?)[ \t]*(?:([A-Za-z_][A-Za-z0-9_]*)|'([^'\n]+)'|\"([^\"\n]+)\")(?=$|[ \t\r\n;&|()])",
                command[index:],
            )
            if match is None:
                return None
            delimiter = next(value for value in match.groups()[1:] if value is not None)
            heredocs.append((delimiter, bool(match.group(1))))
            output.append(" ")
            word_start = True
            index += match.end()
            continue
        if char == "\n" and heredocs:
            output.append("\n")
            word_start = True
            index += 1
            for delimiter, strip_tabs in heredocs:
                while index < len(command):
                    end = command.find("\n", index)
                    end = len(command) if end < 0 else end
                    line = command[index:end]
                    index = end + (end < len(command))
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                else:
                    return None
            heredocs.clear()
            continue
        elif not quote:
            word_start = char in " \t\r\n;&|()<>"
        output.append(char)
        index += 1
    return None if quote or heredocs else "".join(output)


def _audit_remote_write_kinds(command: str, cwd: str, *, depth: int = 0) -> set[str]:
    """Recognize bounded executable segments without altering gh enforcement."""
    if depth >= MAX_NESTED_SHELL_DEPTH:
        return set()
    command = _audit_shell_text(command)
    if command is None:
        return set()
    operations: set[str] = set()
    words = _tokenize_shell_words(command)
    for index, word in enumerate(words):
        if not word.literal or _executable_shell_position(words, index) is None:
            continue
        executable = Path(word.value).name
        end = next(
            (offset for offset in range(index + 1, len(words)) if words[offset].command_boundary),
            len(words),
        )
        if executable == "git" and _literal_git_push(words[index + 1 : end]):
            operations.add("git-push")
        if executable == "gh":
            # Reconstruct this executable argv only; never feed heredoc/comment
            # text or an unprocessed nested shell into the shared classifier.
            segment = shlex.join(part.value for part in words[index:end])
            if any(
                op.kind == "write" and op.summary != "gh repo set-default"
                for op in classify_gh_operations(segment, cwd)
            ):
                operations.add("gh-write")
        if executable in {"bash", "dash", "ksh", "sh", "zsh"}:
            nested = _shell_command_argument([part.value for part in words[:end]], index)
            if nested is not None:
                operations.update(_audit_remote_write_kinds(nested, cwd, depth=depth + 1))
    for nested in _command_substitutions(command):
        operations.update(_audit_remote_write_kinds(nested, cwd, depth=depth + 1))
    return operations


def _has_literal_git_push(command: str, *, depth: int = 0) -> bool:
    return "git-push" in _audit_remote_write_kinds(command, os.getcwd(), depth=depth)


def _record_remote_write_observations(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
    command: str,
    cwd: str,
    revision: str,
) -> None:
    operations = _audit_remote_write_kinds(command, cwd)
    if not operations:
        return
    agent_id = payload.get("agent_id")
    has_agent_id = isinstance(agent_id, str) and bool(agent_id.strip())
    # Claude documents agent_id on subagent tool events. A client label and
    # payload field are observations, never a trusted publication grant. Missing
    # metadata does not prove root identity, even though legacy activity scoping
    # uses "root" as its default key.
    reported_role = "worker" if agent == "claude" and has_agent_id else "unknown"
    role_source = (
        "claude.agent_id" if reported_role == "worker"
        else "unvalidated-client.agent_id" if has_agent_id
        else "missing-agent-id"
    )
    session_id, _, _ = _payload_context(payload)
    agent_scope = _runtime_id("agent", agent_id) if has_agent_id else "unknown"
    runtime = json.dumps(_payload_runtime(payload), sort_keys=True)
    for operation in sorted(operations):
        connection.execute(
            """
            INSERT OR IGNORE INTO remote_write_observations (
                observed_at, session_id, agent_scope, tool_use_id, agent,
                reported_role, role_source, operation, skill_revision, runtime_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                isoformat(utc_now()), session_id, agent_scope,
                _tool_use_id(payload) or None, agent, reported_role, role_source,
                operation, revision or skill_revision(), runtime,
            ),
        )


def _pre_tool_use(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
    mode: str,
) -> dict[str, Any] | None:
    session_id, cwd, _ = _payload_context(payload)
    command = _command_from_payload(payload)
    writes = [
        op
        for op in classify_gh_operations(command, cwd)
        if op.kind == "write"
    ]
    revision = skill_revision() if writes else ""
    with _write_transaction(connection):
        # A still-running pre-upgrade hook can write raw identifiers after
        # connect-time migration. Absorb them under the same writer lock as
        # this event so its state transition cannot race past pending work.
        _migrate_legacy_hook_state(connection)
        _record_remote_write_observations(
            connection, payload, agent=agent, command=command, cwd=cwd,
            revision=revision,
        )
        turn_id = _turn_id(connection, payload, remember_tool=True)
        # A later broad PR read cannot replace or overwrite an outstanding
        # exact comment obligation, even via an equivalent REST target.
        awaiting_comment = {
            key
            for row in _pending_for_turn(connection, session_id, turn_id)
            if "-comment:id:" in str(row["readback_keys"] or "")
            for key in _equivalent_workflow_keys(row["workflow_key"])
        } if writes else set()
        violations = [
            op
            for op in writes
            if len(writes) > 1 or op.workflow_key in awaiting_comment or not _preflight_seen(
                connection,
                session_id,
                turn_id,
                op.workflow_key,
                workflow_dispatch=op.workflow_dispatch,
            )
        ]
        pending_create_labels = sorted(
            {
                op.workflow_label
                for op in violations
                if _creation_group(op) is not None
                and (
                    (row := _activity(connection, session_id, turn_id, op.workflow_key))
                    is not None
                    and int(row["pending_write"] or 0) == 1
                )
            }
        )
        denied = mode == "enforce" and bool(violations)
        outcome = "prevented" if denied else "escaped"
        for operation in violations:
            record_encounter(
                connection,
                rule_id="GH-LIVE-STATE-001",
                workflow_id=operation.workflow_key,
                workflow_label=operation.workflow_label,
                agent=agent,
                outcome=outcome,
                revision=revision,
                detail=(
                    "Multiple GitHub writes in one command." if len(writes) > 1
                    else "Read back the pending comment first." if operation.workflow_key in awaiting_comment
                    else "GitHub write attempted without a separate successful live-state read."
                ),
                **_payload_runtime(payload),
            )
        if not denied:
            violation_keys = {operation.workflow_key for operation in violations}
            for operation in writes:
                if operation.workflow_key not in violation_keys:
                    record_encounter(
                        connection,
                        rule_id="GH-LIVE-STATE-001",
                        workflow_id=operation.workflow_key,
                        workflow_label=operation.workflow_label,
                        agent=agent,
                        outcome="passed",
                        revision=revision,
                        detail="Separate live-state read observed before the write attempt.",
                        **_payload_runtime(payload),
                    )
                if _creation_group(operation) is not None:
                    _increment_create_attempt(
                        connection,
                        session_id=session_id,
                        turn_id=turn_id,
                        operation=operation,
                        readback_keys=_pre_write_readback_keys(
                            operation, agent=agent
                        ),
                    )
                else:
                    _consume_preflight_aliases(
                        connection, session_id, turn_id, operation
                    )
                    _upsert_activity(
                        connection,
                        session_id=session_id,
                        turn_id=turn_id,
                        operation=operation,
                        preflight_seen=0,
                        pending_write=1,
                        pending_summary=operation.summary,
                        readback_keys=_pre_write_readback_keys(
                            operation, agent=agent
                        ),
                    )
    if not violations:
        if agent == "antigravity":
            return {"decision": "allow"}
        return None
    labels = ", ".join(sorted({operation.workflow_label for operation in violations}))
    unresolved = [
        op
        for op in violations
        if _target_resolution(op.workflow_key, op.workflow_label) == "unresolved_target"
    ]
    if len(writes) > 1:
        reason = "Run one GitHub mutation per command, with separate preflight and readback."
    elif any(op.workflow_key in awaiting_comment for op in violations):
        reason = f"Read back the pending comment by its returned ID before writing to {labels}."
    elif len(unresolved) == len(violations):
        reason = (
            f"Cannot establish an exact GitHub target for {labels}; preflight "
            "verification is unsupported. Use a statically identified target. "
            "This coverage gap is not proof that no read occurred."
        )
    else:
        reason = (
            f"Run and inspect a separate live-state read before writing to {labels}."
        )
        if pending_create_labels:
            pending_text = ", ".join(pending_create_labels)
            reason += (
                f" A prior write to {pending_text} still needs readback first "
                "(verify the created object with a separate view/GET read before "
                "running a fresh list preflight)."
            )
        if unresolved:
            reason += " Some targets are unresolved; those checks are coverage gaps, not demonstrated violations."
    if mode == "enforce":
        if agent == "antigravity":
            return {"decision": "deny", "reason": reason}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    if agent == "antigravity":
        return {"decision": "allow", "reason": reason}
    warning = f"SECQUOIA audit ({INSTALLATION_ID}): {reason}"
    if agent == "codex":
        return {"systemMessage": warning}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": warning,
        }
    }


def _post_tool_use(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
) -> list[str]:
    session_id, cwd, _ = _payload_context(payload)
    operations = classify_gh_operations(_command_from_payload(payload), cwd)
    reads = [
        operation
        for operation in operations
        if operation.kind == "read" and operation.read_eligible
    ]
    writes = [operation for operation in operations if operation.kind == "write"]
    creation_writes = [write for write in writes if _creation_group(write) is not None]
    successful = _successful_response(payload, agent)
    revision = skill_revision() if successful and operations else ""
    with _write_transaction(connection):
        _migrate_legacy_hook_state(connection)
        tool_use_id = _tool_use_id(payload)
        if creation_writes and _completed_tool_event(
            connection, session_id, tool_use_id
        ):
            _forget_tool(connection, payload)
            return []
        has_tool_mapping = _has_tool_mapping(connection, payload)
        correlated = (
            agent != "claude"
            or bool(payload.get("turn_id") or payload.get("prompt_id"))
            or has_tool_mapping
        )
        turn_id = _turn_id(connection, payload)
        if not successful:
            for write in writes:
                if _creation_group(write) is not None and not has_tool_mapping:
                    _increment_create_attempt(
                        connection,
                        session_id=session_id,
                        turn_id=turn_id,
                        operation=write,
                        readback_keys=_pre_write_readback_keys(
                            write, agent=agent
                        ),
                    )
                else:
                    _consume_preflight_aliases(
                        connection, session_id, turn_id, write
                    )
                    _upsert_activity(
                        connection,
                        session_id=session_id,
                        turn_id=turn_id,
                        operation=write,
                        preflight_seen=0,
                        pending_write=1,
                        pending_summary=write.summary,
                        readback_keys=_pre_write_readback_keys(
                            write, agent=agent
                        ),
                    )
            labels = sorted({write.workflow_label for write in writes})
            if creation_writes:
                _mark_tool_event_completed(connection, session_id, tool_use_id)
            _forget_tool(connection, payload)
            return labels

        if not correlated:
            reads = []
        resolved_writes = list(writes)
        creation_indexes = [
            index
            for index, write in enumerate(writes)
            if _creation_group(write) is not None
        ]
        if has_tool_mapping and len(creation_indexes) == 1:
            create_index = creation_indexes[0]
            resolved_writes[create_index] = (
                _created_target_from_response(payload, writes[create_index])
                or writes[create_index]
            )
        for original, resolved in zip(writes, resolved_writes, strict=True):
            if original.workflow_key != resolved.workflow_key:
                _consume_create_attempt(
                    connection,
                    session_id=session_id,
                    turn_id=turn_id,
                    operation=original,
                )
        writes = resolved_writes
        pending_before = (
            _pending_for_session(connection, session_id)
            if agent == "codex"
            else _pending_for_turn(connection, session_id, turn_id)
        )
        for read in reads:
            _upsert_activity(
                connection,
                session_id=session_id,
                turn_id=turn_id,
                operation=read,
                preflight_seen=1,
            )
            create_preflight = _creation_preflight(read)
            if create_preflight is not None:
                pending_create = connection.execute(
                    """
                    SELECT 1 FROM hook_activity
                    WHERE session_id = ? AND turn_id = ? AND workflow_key = ?
                      AND pending_write = 1
                    """,
                    (session_id, turn_id, create_preflight.workflow_key),
                ).fetchone()
                if pending_create is None:
                    _upsert_activity(
                        connection,
                        session_id=session_id,
                        turn_id=turn_id,
                        operation=create_preflight,
                        preflight_seen=1,
                    )

        def _record_readback_cleared(pending_row: sqlite3.Row) -> None:
            pending_operation = GhOperation(
                kind="write",
                workflow_key=pending_row["workflow_key"],
                workflow_label=pending_row["workflow_label"],
                repo_key=pending_row["repo_key"],
                summary=pending_row["pending_summary"],
            )
            if (
                _creation_group(pending_operation) is not None
                and int(pending_row["pending_count"] or 0) > 1
            ):
                _consume_create_attempt(
                    connection,
                    session_id=session_id,
                    turn_id=str(pending_row["turn_id"]),
                    operation=pending_operation,
                )
            else:
                _upsert_activity(
                    connection,
                    session_id=session_id,
                    turn_id=str(pending_row["turn_id"]),
                    operation=pending_operation,
                    pending_write=0,
                    pending_summary="",
                    readback_keys="",
                )
            record_encounter(
                connection,
                rule_id="GH-WRITE-READBACK-001",
                workflow_id=pending_row["workflow_key"],
                workflow_label=pending_row["workflow_label"],
                agent=agent,
                outcome="passed",
                revision=revision,
                detail="Separate post-write readback observed.",
                **_payload_runtime(payload),
            )

        exact_matched_pending_indexes: set[int] = set()
        for pending_idx, pending in enumerate(pending_before):
            pending_key = str(pending["workflow_key"])
            accepted_keys = set(str(pending["readback_keys"] or "").split())
            if not any("-comment:id:" in key for key in accepted_keys):
                accepted_keys.update(_equivalent_workflow_keys(pending_key))
            matching_read = any(read.workflow_key in accepted_keys for read in reads)
            if matching_read:
                exact_matched_pending_indexes.add(pending_idx)
                _record_readback_cleared(pending)

        consumed_fallback_reads: set[int] = set()
        for pending_idx, pending in enumerate(pending_before):
            if pending_idx in exact_matched_pending_indexes:
                continue
            accepted_keys = set(str(pending["readback_keys"] or "").split())
            if not accepted_keys:
                continue
            pending_repo_key = str(pending["repo_key"])
            matched_read_idx = next(
                (
                    read_idx
                    for read_idx, read in enumerate(reads)
                    if read_idx not in consumed_fallback_reads
                    and _matches_fallback_readback(
                        pending_repo_key, accepted_keys, read
                    )
                ),
                None,
            )
            if matched_read_idx is not None:
                consumed_fallback_reads.add(matched_read_idx)
                _record_readback_cleared(pending)

        for write in writes:
            readback_keys = _created_comment_readback_keys(
                payload, write, agent=agent
            )
            if _creation_group(write) is not None and not has_tool_mapping:
                _increment_create_attempt(
                    connection,
                    session_id=session_id,
                    turn_id=turn_id,
                    operation=write,
                    readback_keys=readback_keys,
                )
            else:
                _consume_preflight_aliases(
                    connection, session_id, turn_id, write
                )
                _upsert_activity(
                    connection,
                    session_id=session_id,
                    turn_id=turn_id,
                    operation=write,
                    preflight_seen=0,
                    pending_write=1,
                    pending_summary=write.summary,
                    readback_keys=readback_keys,
                )
        if creation_writes:
            _mark_tool_event_completed(connection, session_id, tool_use_id)
        _forget_tool(connection, payload)
        return []


def _clear_turn_state(
    connection: sqlite3.Connection, session_id: str, turn_id: str
) -> None:
    with _write_transaction(connection):
        connection.execute(
            "DELETE FROM hook_activity WHERE session_id = ? AND turn_id = ?",
            (session_id, turn_id),
        )
        connection.execute(
            "DELETE FROM hook_tools WHERE session_id = ? AND turn_id = ?",
            (session_id, turn_id),
        )


def _finalize_session_activity(
    connection: sqlite3.Connection,
    session_id: str,
    *,
    agent: str,
    detail: str,
    clear_tools: bool,
    clear_session: bool = False,
    revision: str | None = None,
    runtime: dict[str, str | None] | None = None,
) -> list[str]:
    current_revision = revision or skill_revision()
    with _write_transaction(connection):
        _migrate_legacy_hook_state(connection)
        pending = connection.execute(
            """
            SELECT * FROM hook_activity
            WHERE session_id = ? AND pending_write = 1
            ORDER BY turn_id, workflow_label
            """,
            (session_id,),
        ).fetchall()
        for row in pending:
            record_encounter(
                connection,
                rule_id="GH-WRITE-READBACK-001",
                workflow_id=row["workflow_key"],
                workflow_label=row["workflow_label"],
                agent=agent,
                outcome="escaped",
                revision=current_revision,
                detail=detail,
                **(runtime or {}),
            )
        connection.execute(
            "DELETE FROM hook_activity WHERE session_id = ?", (session_id,)
        )
        if clear_tools:
            connection.execute(
                "DELETE FROM hook_tools WHERE session_id = ?", (session_id,)
            )
        if clear_session:
            connection.execute(
                "DELETE FROM hook_sessions WHERE session_id = ?", (session_id,)
            )
    return sorted({str(row["workflow_label"]) for row in pending})


def _stop(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
    mode: str,
) -> dict[str, Any]:
    session_id, _, _ = _payload_context(payload)
    revision = skill_revision()
    with _write_transaction(connection):
        _migrate_legacy_hook_state(connection)
        turn_id = _turn_id(connection, payload)
        pending = (
            _pending_for_session(connection, session_id)
            if agent == "codex"
            else _pending_for_turn(connection, session_id, turn_id)
        )
        if not pending:
            if agent == "codex":
                connection.execute(
                    "DELETE FROM hook_activity WHERE session_id = ?", (session_id,)
                )
                connection.execute(
                    "DELETE FROM hook_tools WHERE session_id = ?", (session_id,)
                )
            else:
                _clear_turn_state(connection, session_id, turn_id)
            return {}

        # Block at most once per stop attempt: stop_hook_active marks the
        # re-entry after a prior block, and blocking again would loop an agent
        # that cannot perform the readback (for example, gh became
        # unavailable). The re-entry downgrades to an escape with an advisory.
        if agent == "antigravity":
            raw_continuation = payload.get("continuationActive")
            if isinstance(raw_continuation, bool):
                continuation = raw_continuation
            else:
                execution_num = _nonnegative_int(payload.get("executionNum"))
                continuation = execution_num is not None and execution_num > 1
            already_continued = (
                continuation
                or payload.get("terminationReason")
                in {
                    "MAX_INVOCATIONS",
                    "MAX_FORCED_INVOCATIONS",
                    "MAX_TOKEN_BUDGET_EXCEEDED",
                    "TERMINAL_CUSTOM_HOOK",
                    "USER_CANCELED",
                    "ERROR",
                }
                or payload.get("stop_hook_active") is True
            )
        else:
            already_continued = payload.get("stop_hook_active") is True
        should_block = mode == "enforce" and not already_continued
        outcome = "prevented" if should_block else "escaped"
        for row in pending:
            record_encounter(
                connection,
                rule_id="GH-WRITE-READBACK-001",
                workflow_id=row["workflow_key"],
                workflow_label=row["workflow_label"],
                agent=agent,
                outcome=outcome,
                revision=revision,
                detail="Turn stopped with an unverified GitHub write.",
                **_payload_runtime(payload),
            )
        if not should_block:
            if agent == "codex":
                connection.execute(
                    "DELETE FROM hook_activity WHERE session_id = ?", (session_id,)
                )
                connection.execute(
                    "DELETE FROM hook_tools WHERE session_id = ?", (session_id,)
                )
            else:
                _clear_turn_state(connection, session_id, turn_id)
    labels = ", ".join(row["workflow_label"] for row in pending)
    unresolved = [
        row
        for row in pending
        if _target_resolution(row["workflow_key"], row["workflow_label"])
        == "unresolved_target"
    ]
    if len(unresolved) == len(pending):
        reason = (
            f"Cannot match an exact readback for unresolved GitHub targets: {labels}. "
            "This is a target-resolution coverage gap, not proof that no readback occurred."
        )
    else:
        reason = f"Re-read and verify the GitHub write to {labels} before finishing."
        if unresolved:
            reason += " Some targets are unresolved; those checks are coverage gaps, not demonstrated violations."
    if should_block:
        if agent == "antigravity":
            return {"decision": "continue", "reason": reason}
        return {"decision": "block", "reason": reason}
    if agent == "antigravity":
        return {"decision": "stop", "reason": reason}
    return {"systemMessage": f"SECQUOIA audit ({INSTALLATION_ID}): {reason}"}


def _user_prompt_submit(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
) -> dict[str, Any] | None:
    session_id, _, _ = _payload_context(payload)
    revision = skill_revision()
    # Rotation and cleanup are one serialized boundary transition.
    with _write_transaction(connection):
        _migrate_legacy_hook_state(connection)
        _advance_session_epoch(connection, session_id)
        labels = _finalize_session_activity(
            connection,
            session_id,
            agent=agent,
            detail=(
                "A new user turn began with an unverified GitHub write from the "
                "previous turn."
            ),
            clear_tools=False,
            revision=revision,
            runtime=_payload_runtime(payload),
        )
    if not labels:
        return None
    targets = ", ".join(labels)
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": (
                f"SECQUOIA audit ({INSTALLATION_ID}): The previous turn ended "
                f"with an unverified GitHub write to {targets}. Re-read it before "
                "relying on its outcome."
            ),
        }
    }


def _session_start(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
) -> dict[str, Any] | None:
    if str(payload.get("source") or "").lower() == "compact":
        return None
    session_id, _, _ = _payload_context(payload)
    labels = _finalize_session_activity(
        connection,
        session_id,
        agent=agent,
        detail="A session boundary was reached with an unverified GitHub write.",
        clear_tools=True,
        clear_session=True,
        runtime=_payload_runtime(payload),
    )
    if not labels:
        return None
    targets = ", ".join(labels)
    warning = (
        f"SECQUOIA audit ({INSTALLATION_ID}): Recovered an unverified "
        f"GitHub write to {targets}. Re-read it before relying on its outcome."
    )
    if agent == "antigravity":
        return {
            "injectSteps": [
                {"systemMessage": {"systemMessage": warning}}
            ]
        }
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": warning,
        }
    }


def _finalize_nonblocking_boundary(
    connection: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    agent: str,
    detail: str,
    clear_session: bool = False,
) -> None:
    session_id, _, _ = _payload_context(payload)
    _finalize_session_activity(
        connection,
        session_id,
        agent=agent,
        detail=detail,
        clear_tools=True,
        clear_session=clear_session,
        runtime=_payload_runtime(payload),
    )


def run_hook(
    payload: dict[str, Any],
    *,
    agent: str,
    mode: str,
    explicit_state_dir: str | None = None,
) -> dict[str, Any] | None:
    connection = connect_database(explicit_state_dir)
    try:
        _, _, event = _payload_context(payload)
        if event == "SessionStart":
            return _session_start(connection, payload, agent=agent)
        if event == "UserPromptSubmit":
            return _user_prompt_submit(connection, payload, agent=agent)
        if event == "PreToolUse":
            return _pre_tool_use(connection, payload, agent=agent, mode=mode)
        if event == "PostToolUse":
            _post_tool_use(connection, payload, agent=agent)
            return None
        if event == "PostToolUseFailure":
            labels = _post_tool_use(connection, payload, agent=agent)
            if not labels:
                return None
            targets = ", ".join(labels)
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUseFailure",
                    "additionalContext": (
                        f"SECQUOIA audit ({INSTALLATION_ID}): The failed command "
                        f"may have written to {targets}. Perform an exact readback "
                        "before relying on its outcome."
                    ),
                }
            }
        if event in {"Stop", "SubagentStop"}:
            return _stop(connection, payload, agent=agent, mode=mode)
        if event == "StopFailure":
            _finalize_nonblocking_boundary(
                connection,
                payload,
                agent=agent,
                detail="The turn failed with an unverified GitHub write.",
            )
            return None
        if event == "SessionEnd":
            _finalize_nonblocking_boundary(
                connection,
                payload,
                agent=agent,
                detail="The session ended with an unverified GitHub write.",
                clear_session=True,
            )
            return None
        return None
    finally:
        connection.close()


def _owned_handler(handler: Any) -> bool:
    return isinstance(handler, dict) and INSTALLATION_ID in str(
        handler.get("command", "")
    )


def _extract_hook_runner(tokens: Sequence[str]) -> Path | None:
    if not tokens:
        return None
    index = 1
    while index < len(tokens) and tokens[index] == "-B":
        index += 1
    if (
        index + 1 >= len(tokens)
        or tokens[index].startswith("-")
        or tokens[index + 1] != "hook"
    ):
        return None
    return Path(tokens[index])


def _remove_owned_hooks(
    document: dict[str, Any], scripts: Iterable[Path] | None = None
) -> bool:
    allowed = {str(path.resolve()) for path in scripts} if scripts is not None else None

    def removable(handler: Any) -> bool:
        if not _owned_handler(handler):
            return False
        if allowed is None:
            return True
        try:
            command = shlex.split(handler["command"])
        except (TypeError, ValueError):
            return False
        runner = _extract_hook_runner(command)
        return runner is not None and str(runner.resolve()) in allowed

    changed = False
    hooks = document.get("hooks")
    if not isinstance(hooks, dict):
        return False
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                kept_groups.append(group)
                continue
            handlers = [handler for handler in group["hooks"] if not removable(handler)]
            if len(handlers) != len(group["hooks"]):
                changed = True
            if handlers:
                updated = dict(group)
                updated["hooks"] = handlers
                kept_groups.append(updated)
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    return changed


def _atomic_json_write(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    try:
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, sort_keys=False)
            handle.write("\n")
        os.chmod(temporary_name, mode)
        os.replace(temporary_name, path)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def _load_hook_document(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict):
        raise ValueError(f"{path} must contain a JSON object")
    hooks = document.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f"{path}: 'hooks' must be a JSON object")
    return document


def _load_hooks(path: Path) -> dict[str, Any]:
    return _load_hook_document(
        path, {"description": "User lifecycle hooks.", "hooks": {}}
    )


def _backup_if_present(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = utc_now().strftime("%Y%m%dT%H%M%S%fZ")
    backup = path.with_name(f"{path.name}.bak.{stamp}")
    shutil.copy2(path, backup)
    return backup


def install_codex_hooks(
    codex_home: Path, script: Path, mode: str
) -> tuple[Path, Path | None]:
    hooks_path = codex_home / "hooks.json"
    document = _load_hooks(hooks_path)
    _remove_owned_hooks(document)
    command = (
        f"{shlex.quote(sys.executable)} -B {shlex.quote(str(script))} hook --agent codex "
        f"--mode {mode} --installation-id {INSTALLATION_ID}"
    )
    handler = {
        "type": "command",
        "command": command,
        "timeout": 5,
        "statusMessage": "Checking SECQUOIA workflow invariants",
    }
    hooks = document["hooks"]
    for event in ("PreToolUse", "PostToolUse"):
        hooks.setdefault(event, []).append(
            {"matcher": "^Bash$", "hooks": [dict(handler)]}
        )
    boundary_handler = dict(handler)
    boundary_handler.pop("statusMessage", None)
    hooks.setdefault("SessionStart", []).append(
        {"matcher": "startup|resume|clear", "hooks": [dict(boundary_handler)]}
    )
    for event in ("UserPromptSubmit", "Stop"):
        hooks.setdefault(event, []).append({"hooks": [dict(boundary_handler)]})
    rendered = json.dumps(document, indent=2, sort_keys=False) + "\n"
    if hooks_path.exists() and hooks_path.read_text(encoding="utf-8") == rendered:
        return hooks_path, None
    backup = _backup_if_present(hooks_path)
    _atomic_json_write(hooks_path, document)
    return hooks_path, backup


def install_claude_hooks(
    settings_path: Path, script: Path, mode: str
) -> tuple[Path, Path | None]:
    # Claude Code reads lifecycle hooks from settings.json alongside unrelated
    # user settings, so only the "hooks" key may change. Handlers omit the
    # Codex-only statusMessage field; the timeout is in seconds for both tools.
    document = _load_hook_document(settings_path, {"hooks": {}})
    _remove_owned_hooks(document)
    command = (
        f"{shlex.quote(sys.executable)} -B {shlex.quote(str(script))} hook --agent claude "
        f"--mode {mode} --installation-id {INSTALLATION_ID}"
    )
    handler = {"type": "command", "command": command, "timeout": 5}
    hooks = document["hooks"]
    for event in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        hooks.setdefault(event, []).append(
            {"matcher": "Bash", "hooks": [dict(handler)]}
        )
    hooks.setdefault("SessionStart", []).append(
        {"matcher": "startup|resume|clear|fork", "hooks": [dict(handler)]}
    )
    for event in (
        "UserPromptSubmit",
        "Stop",
        "SubagentStop",
        "StopFailure",
        "SessionEnd",
    ):
        hooks.setdefault(event, []).append({"hooks": [dict(handler)]})
    rendered = json.dumps(document, indent=2, sort_keys=False) + "\n"
    if settings_path.exists() and settings_path.read_text(encoding="utf-8") == rendered:
        return settings_path, None
    backup = _backup_if_present(settings_path)
    _atomic_json_write(settings_path, document)
    return settings_path, backup


def uninstall_claude_hooks(
    settings_path: Path, scripts: Iterable[Path] | None = None
) -> tuple[Path, Path | None, bool]:
    if not settings_path.exists():
        return settings_path, None, False
    document = _load_hook_document(settings_path, {"hooks": {}})
    changed = _remove_owned_hooks(document, scripts)
    if not changed:
        return settings_path, None, False
    if document.get("hooks") == {}:
        del document["hooks"]
    backup = _backup_if_present(settings_path)
    _atomic_json_write(settings_path, document)
    return settings_path, backup, True


def uninstall_codex_hooks(
    codex_home: Path, scripts: Iterable[Path] | None = None
) -> tuple[Path, Path | None, bool]:
    hooks_path = codex_home / "hooks.json"
    if not hooks_path.exists():
        return hooks_path, None, False
    document = _load_hooks(hooks_path)
    changed = _remove_owned_hooks(document, scripts)
    if not changed:
        return hooks_path, None, False
    backup = _backup_if_present(hooks_path)
    _atomic_json_write(hooks_path, document)
    return hooks_path, backup, True


def _remove_owned_antigravity_hooks(
    document: dict[str, Any], scripts: Iterable[Path] | None = None
) -> bool:
    allowed = {str(path.resolve()) for path in scripts} if scripts is not None else None

    def removable(handler: Any) -> bool:
        if not _owned_handler(handler):
            return False
        if allowed is None:
            return True
        try:
            command = shlex.split(handler["command"])
        except (TypeError, ValueError):
            return False
        runner = _extract_hook_runner(command)
        return runner is not None and str(runner.resolve()) in allowed

    changed = False
    for hook_name in list(document):
        hook_spec = document[hook_name]
        if not isinstance(hook_spec, dict):
            continue
        has_owned = False
        all_removable = True
        for event, handlers_or_groups in hook_spec.items():
            if not isinstance(handlers_or_groups, list):
                continue
            for item in handlers_or_groups:
                if isinstance(item, dict) and "hooks" in item:
                    for h in item["hooks"]:
                        if _owned_handler(h):
                            has_owned = True
                            if not removable(h):
                                all_removable = False
                        else:
                            all_removable = False
                elif isinstance(item, dict):
                    if _owned_handler(item):
                        has_owned = True
                        if not removable(item):
                            all_removable = False
                    else:
                        all_removable = False
        if has_owned and all_removable:
            del document[hook_name]
            changed = True
    return changed


def _load_antigravity_hook_document(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return document


def install_antigravity_hooks(
    hooks_path: Path, script: Path, mode: str
) -> tuple[Path, Path | None]:
    document = _load_antigravity_hook_document(hooks_path)
    _remove_owned_antigravity_hooks(document)
    base_command = (
        f"{shlex.quote(sys.executable)} -B {shlex.quote(str(script))} hook --agent antigravity "
        f"--mode {mode} --installation-id {INSTALLATION_ID}"
    )
    hook_spec = {
        "PreToolUse": [
            {
                "matcher": "run_command",
                "hooks": [{"type": "command", "command": f"{base_command} --event PreToolUse", "timeout": 5}],
            }
        ],
        "PostToolUse": [
            {
                "matcher": "run_command",
                "hooks": [{"type": "command", "command": f"{base_command} --event PostToolUse", "timeout": 5}],
            }
        ],
        "SessionStart": [
            {"type": "command", "command": f"{base_command} --event SessionStart", "timeout": 5}
        ],
        "Stop": [
            {"type": "command", "command": f"{base_command} --event Stop", "timeout": 5}
        ],
    }
    document["secquoia-hooks"] = hook_spec
    rendered = json.dumps(document, indent=2, sort_keys=False) + "\n"
    if hooks_path.exists() and hooks_path.read_text(encoding="utf-8") == rendered:
        return hooks_path, None
    backup = _backup_if_present(hooks_path)
    _atomic_json_write(hooks_path, document)
    return hooks_path, backup


def uninstall_antigravity_hooks(
    hooks_path: Path, scripts: Iterable[Path] | None = None
) -> tuple[Path, Path | None, bool]:
    if not hooks_path.exists():
        return hooks_path, None, False
    document = _load_antigravity_hook_document(hooks_path)
    changed = _remove_owned_antigravity_hooks(document, scripts)
    if not changed:
        return hooks_path, None, False
    backup = _backup_if_present(hooks_path)
    _atomic_json_write(hooks_path, document)
    return hooks_path, backup, True


def _command_record(args: argparse.Namespace) -> int:
    connection = connect_database(args.state_dir)
    try:
        identifier = record_encounter(
            connection,
            rule_id=args.rule_id,
            workflow_id=args.workflow_id,
            workflow_label=args.workflow_label or args.workflow_id,
            agent=args.agent,
            outcome=args.outcome,
            revision=args.skill_revision or skill_revision(),
            detail=args.detail,
            dedupe_hours=args.dedupe_hours,
            **{field: getattr(args, field, None) for field in RUNTIME_FIELDS},
        )
    finally:
        connection.close()
    print(identifier)
    return 0


def _command_report(args: argparse.Namespace) -> int:
    with report_database(args.state_dir) as connection:
        if getattr(args, "remote_write_audit", False):
            audit = report_remote_write_observations(connection, since_days=args.since_days)
            if args.json:
                print(json.dumps(audit, indent=2))
            else:
                print(audit["coverage_note"])
                for row in audit["observations"]:
                    print(
                        f"{row['agent']} role={row['reported_role']} "
                        f"source={row['role_source']}: {row['attempts']} "
                        f"{row['operation']} attempts; revision={row['skill_revision']}"
                    )
            return 0
        if connection is None:
            rows = []
        else:
            rows = report_encounters(
                connection,
                since_days=args.since_days,
                min_encounters=args.min_encounters,
            )
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print(
            f"No recurring candidates: fewer than {args.min_encounters} independent "
            f"violations per rule in the last {args.since_days} days."
        )
        return 0
    for row in rows:
        print(
            f"{row['rule_id']} [{row['skill']}]: {row['violations']} violations "
            f"across {row['distinct_targets']} targets / {row['opportunities']} opportunities "
            f"({row['prevented']} prevented, {row['escaped']} escaped); "
            f"agents={','.join(row['agents'])}; {row['description']}"
        )
        for cohort in row["runtime_observations"]:
            labels = ", ".join(
                f"{field}={cohort[field] or 'unknown'}" for field in RUNTIME_FIELDS
            )
            print(
                f"  Observed events: agent={cohort['agent']}, {labels}, "
                f"event={cohort['event']}, revision={cohort['skill_revision']}; "
                f"{cohort['observations']} observations "
                f"({cohort['passed']} passed, {cohort['prevented']} prevented, "
                f"{cohort['escaped']} escaped; {cohort['unresolved_target']} unresolved target observations)."
            )
        print(
            f"  Target coverage: {row['unresolved_target_episodes']} unresolved episodes; "
            f"{row['legacy_inferred_target_episodes']} legacy episode assessments inferred "
            f"from labels; eligible for lessons={row['eligible_for_lessons']}. "
            f"{row['target_resolution_note']}"
        )
        print(
            f"  Legacy observations with unknown runtime/outcome: "
            f"{row['unattributed_legacy_observations']}. {row['attribution_note']}"
        )
    return 0


def _command_hook(args: argparse.Namespace) -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as error:
        print(f"invalid hook JSON: {error}", file=sys.stderr)
        return 1
    if not isinstance(payload, dict):
        print("hook input must be a JSON object", file=sys.stderr)
        return 1
    if getattr(args, "event", None):
        payload.setdefault("hook_event_name", args.event)
    try:
        output = run_hook(
            payload,
            agent=args.agent,
            mode=args.mode,
            explicit_state_dir=args.state_dir,
        )
    except sqlite3.OperationalError as error:
        if args.mode != "audit":
            raise
        print(f"encounter ledger audit skipped ({error})", file=sys.stderr)
        if args.agent == "antigravity":
            print("{}")
        return 0
    if output is not None:
        print(json.dumps(output, separators=(",", ":")))
    elif args.agent == "antigravity":
        print("{}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    record = subparsers.add_parser(
        "record", help="record one rule opportunity or violation"
    )
    record.add_argument("--rule-id", required=True, choices=sorted(RULES))
    record.add_argument("--workflow-id", required=True)
    record.add_argument("--workflow-label")
    record.add_argument("--agent", required=True)
    record.add_argument("--outcome", required=True, choices=sorted(OUTCOME_RANK))
    record.add_argument("--skill-revision")
    for field in RUNTIME_FIELDS:
        record.add_argument(
            "--" + field.replace("_", "-"),
            help="optional observed runtime label; omit when unknown",
        )
    record.add_argument("--detail", default="")
    record.add_argument("--dedupe-hours", type=int, default=DEFAULT_DEDUPE_HOURS)
    record.add_argument("--state-dir")
    record.set_defaults(function=_command_record)

    report = subparsers.add_parser(
        "report", help="show rules eligible for lessons review"
    )
    report.add_argument("--since-days", type=int, default=DEFAULT_REPORT_DAYS)
    report.add_argument("--min-encounters", type=int, default=DEFAULT_MIN_ENCOUNTERS)
    report.add_argument("--state-dir")
    report.add_argument("--json", action="store_true")
    report.add_argument(
        "--remote-write-audit", action="store_true",
        help="show separate remote-write attempt observations, without authorization judgments",
    )
    report.set_defaults(function=_command_report)

    hook = subparsers.add_parser(
        "hook", help="consume one Codex, Claude, or Antigravity hook event from stdin"
    )
    hook.add_argument("--agent", required=True)
    hook.add_argument("--mode", choices=("audit", "enforce"), default="audit")
    hook.add_argument("--event")
    hook.add_argument("--state-dir")
    hook.add_argument(
        "--installation-id", default=INSTALLATION_ID, help=argparse.SUPPRESS
    )
    hook.set_defaults(function=_command_hook)

    install = subparsers.add_parser(
        "install-codex-hooks", help="merge Codex hook handlers"
    )
    install.add_argument("--codex-home", type=Path, required=True)
    install.add_argument("--script", type=Path, default=Path(__file__).resolve())
    install.add_argument("--mode", choices=("audit", "enforce"), default="audit")

    def command_install(args: argparse.Namespace) -> int:
        path, backup = install_codex_hooks(args.codex_home, args.script, args.mode)
        message = f"Installed Codex encounter hooks in {path} ({args.mode} mode)."
        if backup:
            message += f" Previous file backed up to {backup}."
        print(message)
        return 0

    install.set_defaults(function=command_install)

    uninstall = subparsers.add_parser(
        "uninstall-codex-hooks", help="remove owned Codex handlers"
    )
    uninstall.add_argument("--codex-home", type=Path, required=True)
    uninstall.add_argument(
        "--script",
        type=Path,
        action="append",
        help="remove only hooks for this script (repeatable)",
    )

    def command_uninstall(args: argparse.Namespace) -> int:
        path, backup, changed = uninstall_codex_hooks(args.codex_home, args.script)
        if changed:
            print(f"Removed Codex encounter hooks from {path}; backup: {backup}.")
        else:
            print(f"No SECQUOIA encounter hooks found in {path}.")
        return 0

    uninstall.set_defaults(function=command_uninstall)

    claude_install = subparsers.add_parser(
        "install-claude-hooks", help="merge Claude Code hook handlers"
    )
    claude_install.add_argument(
        "--settings-path",
        type=Path,
        default=Path.home() / ".claude" / "settings.json",
    )
    claude_install.add_argument("--script", type=Path, default=Path(__file__).resolve())
    claude_install.add_argument("--mode", choices=("audit", "enforce"), default="audit")

    def command_install_claude(args: argparse.Namespace) -> int:
        path, backup = install_claude_hooks(args.settings_path, args.script, args.mode)
        message = f"Installed Claude encounter hooks in {path} ({args.mode} mode)."
        if backup:
            message += f" Previous file backed up to {backup}."
        print(message)
        return 0

    claude_install.set_defaults(function=command_install_claude)

    claude_uninstall = subparsers.add_parser(
        "uninstall-claude-hooks", help="remove owned Claude Code handlers"
    )
    claude_uninstall.add_argument(
        "--settings-path",
        type=Path,
        default=Path.home() / ".claude" / "settings.json",
    )
    claude_uninstall.add_argument(
        "--script",
        type=Path,
        action="append",
        help="remove only hooks for this script (repeatable)",
    )

    def command_uninstall_claude(args: argparse.Namespace) -> int:
        path, backup, changed = uninstall_claude_hooks(args.settings_path, args.script)
        if changed:
            print(f"Removed Claude encounter hooks from {path}; backup: {backup}.")
        else:
            print(f"No SECQUOIA encounter hooks found in {path}.")
        return 0

    claude_uninstall.set_defaults(function=command_uninstall_claude)

    antigravity_install = subparsers.add_parser(
        "install-antigravity-hooks", help="merge Antigravity hook handlers"
    )
    antigravity_install.add_argument("--hooks-path", type=Path, required=True)
    antigravity_install.add_argument(
        "--script", type=Path, default=Path(__file__).resolve()
    )
    antigravity_install.add_argument(
        "--mode", choices=("audit", "enforce"), default="audit"
    )

    def command_install_antigravity(args: argparse.Namespace) -> int:
        path, backup = install_antigravity_hooks(args.hooks_path, args.script, args.mode)
        message = (
            f"Installed Antigravity encounter hooks in {path} ({args.mode} mode)."
        )
        if backup:
            message += f" Previous file backed up to {backup}."
        print(message)
        return 0

    antigravity_install.set_defaults(function=command_install_antigravity)

    antigravity_uninstall = subparsers.add_parser(
        "uninstall-antigravity-hooks", help="remove owned Antigravity handlers"
    )
    antigravity_uninstall.add_argument("--hooks-path", type=Path, required=True)
    antigravity_uninstall.add_argument(
        "--script",
        type=Path,
        action="append",
        help="remove only hooks for this script (repeatable)",
    )

    def command_uninstall_antigravity(args: argparse.Namespace) -> int:
        path, backup, changed = uninstall_antigravity_hooks(args.hooks_path, args.script)
        if changed:
            print(f"Removed Antigravity encounter hooks from {path}; backup: {backup}.")
        else:
            print(f"No SECQUOIA encounter hooks found in {path}.")
        return 0

    antigravity_uninstall.set_defaults(function=command_uninstall_antigravity)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.function(args))


if __name__ == "__main__":
    raise SystemExit(main())
