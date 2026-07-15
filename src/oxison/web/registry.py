"""The one piece of net-new state the web layer owns: a registry of runs.

The oxison core has no concept of "active runs across repos" — each CLI
invocation is a self-contained process. The server needs that view to:

* list runs (active + finished) for the dashboard;
* refuse to launch two runs writing the same ``output_dir`` (a collision would
  corrupt the manifest / artifacts);
* map a ``run_id`` to the child process so cancel can reach it.

It is intentionally **in-memory** and **not persisted** in v1: a server restart
forgets in-flight runs, which is acceptable for a local single-user tool
(persistence is a documented Phase-6 follow-on). Access is guarded by a lock
because the poll endpoints and the launcher run on the same event loop but the
reaper callback fires from process-exit handling.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

RunKind = Literal["run", "plan", "ideate", "build"]
RunStatus = Literal["starting", "running", "done", "failed", "cancelled"]


@dataclass
class RunRecord:
    """Server-side view of one launched run. ``pid`` is the child's PID; the
    process object itself is held out-of-band by the launcher (not serialized).
    """

    run_id: str
    kind: RunKind
    command: list[str]
    target: str
    output_dir: str
    started_at: str
    status: RunStatus = "starting"
    pid: int | None = None
    exit_code: int | None = None
    error: str | None = None
    #: For builds, the repo whose ``oxison-build/state.db`` the monitor reads.
    repo: str | None = None

    def public(self) -> dict[str, Any]:
        """JSON-able view (drops nothing sensitive — there are no secrets here)."""
        return asdict(self)


class RunRegistry:
    """Thread-safe in-memory registry of runs keyed by ``run_id``."""

    def __init__(self) -> None:
        self._runs: dict[str, RunRecord] = {}
        self._lock = threading.Lock()

    def create(
        self,
        *,
        kind: RunKind,
        command: list[str],
        target: str,
        output_dir: str,
        started_at: str,
        repo: str | None = None,
    ) -> RunRecord:
        run_id = str(uuid.uuid4())
        rec = RunRecord(
            run_id=run_id,
            kind=kind,
            command=command,
            target=target,
            output_dir=output_dir,
            started_at=started_at,
            repo=repo,
        )
        with self._lock:
            self._runs[run_id] = rec
        return rec

    def get(self, run_id: str) -> RunRecord | None:
        with self._lock:
            return self._runs.get(run_id)

    def list(self) -> list[RunRecord]:
        with self._lock:
            # newest first
            return sorted(self._runs.values(), key=lambda r: r.started_at, reverse=True)

    def update(self, run_id: str, **fields: Any) -> None:
        with self._lock:
            rec = self._runs.get(run_id)
            if rec is None:
                return
            for k, v in fields.items():
                setattr(rec, k, v)

    def has_active_output_dir(self, output_dir: str) -> bool:
        """True if a non-terminal run is already writing ``output_dir`` — the
        collision guard the launcher checks before starting a new run."""
        active: set[RunStatus] = {"starting", "running"}
        resolved = str(Path(output_dir).expanduser().resolve())
        with self._lock:
            return any(
                r.status in active
                and str(Path(r.output_dir).expanduser().resolve()) == resolved
                for r in self._runs.values()
            )

    #: The set of output dirs known to the registry — the artifact-viewer
    #: allow-list extends cwd with every dir the server has launched into.
    def known_output_dirs(self) -> set[str]:
        with self._lock:
            return {str(Path(r.output_dir).expanduser().resolve()) for r in self._runs.values()}


__all__ = ["RunRecord", "RunRegistry", "RunKind", "RunStatus"]
