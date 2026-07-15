"""Read-only snapshotters over the on-disk state the CLI writes.

Two contracts, both observed *without* importing the pipeline or engine to run
anything:

* **Runs** — ``.oxison-run.json`` (the :mod:`oxison.manifest` format). Written
  atomically (``os.replace``) after every step, so a plain read is always a
  consistent snapshot. We re-read it on each poll.
* **Builds** — ``oxison-build/state.db`` (the :mod:`oxison.engine.taskstore`
  SQLite spine, WAL + mode ``0644``). Opened with a **read-only** SQLite URI
  (``mode=ro``) on a *separate* connection, so the web layer can never mutate
  the engine's source of truth — even by accident — while a build is mid-write
  (WAL permits concurrent readers).

These return plain JSON-able dicts (not the dataclasses) so the API layer stays
decoupled from the core's internal types.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from ..engine.taskstore import STATE_DB_FILENAME, STATE_DIRNAME
from ..manifest import MANIFEST_FILENAME, STEP_NAMES


def read_manifest(output_dir: Path) -> dict[str, Any] | None:
    """Snapshot ``<output_dir>/.oxison-run.json`` as a plain dict.

    Returns ``None`` if the manifest doesn't exist yet (a just-launched run
    before its first atomic write) or is mid-replace/corrupt — the caller treats
    ``None`` as "no progress recorded yet", not an error.
    """
    path = output_dir / MANIFEST_FILENAME
    try:
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    # Normalize: guarantee every known step is present so the UI can render a
    # stable table even before the manifest has recorded a given step.
    steps = data.get("steps", {})
    _blank = {"status": "pending", "cost_usd": 0.0, "artifact": None, "error": None}
    data["steps"] = {name: steps.get(name, dict(_blank)) for name in STEP_NAMES}
    data["total_cost_usd"] = round(
        sum(float(s.get("cost_usd", 0.0) or 0.0) for s in data["steps"].values()), 6
    )
    return data


def _ro_connect(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection that is **physically** read-only.

    ``mode=ro`` in the URI makes the connection reject every write at the SQLite
    layer, so this is a structural guarantee (a write attempt raises
    ``OperationalError``), not a convention. ``uri=True`` is required for the
    ``file:…?mode=ro`` form.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def build_db_path(repo_root: Path) -> Path:
    """Where the engine keeps its state for a build rooted at ``repo_root``."""
    return repo_root / STATE_DIRNAME / STATE_DB_FILENAME


def read_build_state(repo_root: Path) -> dict[str, Any] | None:
    """Snapshot the build taskstore as ``{"status_counts": …, "tasks": [...]}``.

    Returns ``None`` if no ``state.db`` exists yet (build not started, or a
    dry-run that never created one). Read-only throughout — opens with
    ``mode=ro`` and only ``SELECT``s.
    """
    db_path = build_db_path(repo_root)
    if not db_path.exists():
        return None
    conn = _ro_connect(db_path)
    try:
        counts_rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM task GROUP BY status"
        ).fetchall()
        status_counts = {r["status"]: r["n"] for r in counts_rows}
        task_rows = conn.execute(
            "SELECT identifier, title, status, priority, kind, depends_on, "
            "acceptance, branch, failure_reason, failure_class, dispatch_count, "
            "dispatched_at, merged_at, failed_at "
            "FROM task ORDER BY priority, id"
        ).fetchall()
        tasks = [
            {
                "identifier": r["identifier"],
                "title": r["title"],
                "status": r["status"],
                "priority": r["priority"],
                "kind": r["kind"],
                "depends_on": _loads_list(r["depends_on"]),
                "acceptance": _loads_list(r["acceptance"]),
                "branch": r["branch"],
                "failure_reason": r["failure_reason"],
                "failure_class": r["failure_class"],
                "dispatch_count": r["dispatch_count"],
                "dispatched_at": r["dispatched_at"],
                "merged_at": r["merged_at"],
                "failed_at": r["failed_at"],
            }
            for r in task_rows
        ]
        return {"status_counts": status_counts, "tasks": tasks}
    finally:
        conn.close()


def _loads_list(raw: Any) -> list[str]:
    if not isinstance(raw, str) or not raw:
        return []
    try:
        val = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return [str(x) for x in val] if isinstance(val, list) else []


__all__ = ["build_db_path", "read_build_state", "read_manifest"]
