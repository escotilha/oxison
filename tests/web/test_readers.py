"""Readers: read-only state.db connection + build-state snapshot.

Uses the real :class:`oxison.engine.taskstore.TaskStore` to create a state.db,
then asserts the web reader observes it correctly and cannot write to it.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from oxison.engine.taskstore import TaskStore
from oxison.web.readers import _ro_connect, build_db_path, read_build_state, read_manifest


def _seed_build(repo_root: Path) -> None:
    store = TaskStore.open(repo_root)
    store.add_task("T-001", "first task", priority=1, depends_on=[], acceptance=["does X"])
    store.add_task("T-002", "second task", priority=2, depends_on=["T-001"])
    store.mark_merged("T-001", now="2026-01-01T00:00:00Z")
    store.close()


def test_read_build_state_snapshot(tmp_path: Path) -> None:
    _seed_build(tmp_path)
    state = read_build_state(tmp_path)
    assert state is not None
    assert state["status_counts"].get("merged") == 1
    assert state["status_counts"].get("planned") == 1
    ids = {t["identifier"] for t in state["tasks"]}
    assert ids == {"T-001", "T-002"}
    t2 = next(t for t in state["tasks"] if t["identifier"] == "T-002")
    assert t2["depends_on"] == ["T-001"]


def test_read_build_state_none_when_no_db(tmp_path: Path) -> None:
    assert read_build_state(tmp_path) is None


def test_ro_connection_rejects_writes(tmp_path: Path) -> None:
    _seed_build(tmp_path)
    conn = _ro_connect(build_db_path(tmp_path))
    try:
        # Reads work.
        assert conn.execute("SELECT COUNT(*) FROM task").fetchone()[0] == 2
        # Writes are physically rejected by the mode=ro connection.
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE task SET title = 'hacked' WHERE identifier = 'T-001'")
    finally:
        conn.close()


def test_read_manifest_normalizes_and_totals(tmp_path: Path) -> None:
    import json

    (tmp_path / ".oxison-run.json").write_text(
        json.dumps(
            {
                "run_id": "r",
                "target": "/repo",
                "started_at": "t",
                "steps": {
                    "map": {"status": "done", "cost_usd": 0.5, "artifact": "m", "error": None},
                    "comprehend": {"status": "done", "cost_usd": 1.25, "artifact": "c", "error": None},
                },
            }
        ),
        encoding="utf-8",
    )
    m = read_manifest(tmp_path)
    assert m is not None
    assert m["steps"]["map"]["status"] == "done"
    assert m["steps"]["branch"]["status"] == "pending"  # normalized
    assert m["total_cost_usd"] == 1.75


def test_read_manifest_none_when_absent(tmp_path: Path) -> None:
    assert read_manifest(tmp_path) is None
