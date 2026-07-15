"""Launch oxison commands as child subprocesses and reap them.

The web layer's spine. Each ``run``/``plan``/``ideate``/``build`` runs as a
child ``oxison …`` process in **its own process group** (``start_new_session=
True``) — the same isolation the engine uses for ``claude -p`` workers
(:mod:`oxison.dispatch`). That is what makes *cancel* reliable: a build spawns
its own ``claude -p`` grandchildren, and ``os.killpg`` tears down the whole
group, where killing just the direct child would orphan them.

Spawning is **argv-form** (never a shell string), so a path or flag value can
never be shell-interpreted — the same invariant the rest of oxison holds.

A background thread waits on each child and writes the terminal status back into
the registry, so the poll endpoints see ``done``/``failed`` without the server
having to reap synchronously.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from collections.abc import Sequence

from .registry import RunRegistry


def _oxison_argv(args: Sequence[str]) -> list[str]:
    """Build the argv that re-invokes this same oxison.

    Uses ``sys.executable -m oxison`` so the child is guaranteed to be the
    *installed* oxison in this environment (not a possibly-different ``oxison``
    on ``PATH``), and so it works from a ``uvx``/venv install without a console
    script on ``PATH``.
    """
    return [sys.executable, "-m", "oxison", *args]


class Launcher:
    """Spawns oxison subprocesses and reaps them into the registry."""

    def __init__(self, registry: RunRegistry):
        self._registry = registry
        #: run_id -> (Popen, pgid) for the cancel path. Held out-of-band so the
        #: registry stays JSON-able.
        self._procs: dict[str, tuple[subprocess.Popen[bytes], int | None]] = {}
        self._lock = threading.Lock()

    def launch(self, run_id: str, args: Sequence[str]) -> None:
        """Spawn ``oxison <args>`` for an already-registered run.

        Inherits the server's environment (so the host Claude Code OAuth login,
        ``oxison auth`` keychain, and any ``ANTHROPIC_*``/provider env the
        operator started the server with all flow through) — secrets never
        transit the API.
        """
        argv = _oxison_argv(args)
        try:
            proc = subprocess.Popen(  # noqa: S603 — argv-form, no shell, trusted argv
                argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,  # own process group → killpg on cancel
                env=os.environ.copy(),
            )
        except OSError as exc:
            self._registry.update(run_id, status="failed", error=f"spawn failed: {exc}")
            return
        try:
            pgid: int | None = os.getpgid(proc.pid)
        except OSError:
            pgid = None
        with self._lock:
            self._procs[run_id] = (proc, pgid)
        self._registry.update(run_id, status="running", pid=proc.pid)
        threading.Thread(target=self._reap, args=(run_id, proc), daemon=True).start()

    def _reap(self, run_id: str, proc: subprocess.Popen[bytes]) -> None:
        code = proc.wait()
        with self._lock:
            self._procs.pop(run_id, None)
        rec = self._registry.get(run_id)
        # A cancel sets status='cancelled' before the wait returns; don't
        # clobber it with a failed/done derived from the kill's exit code.
        if rec is not None and rec.status == "cancelled":
            self._registry.update(run_id, exit_code=code)
            return
        self._registry.update(
            run_id,
            status="done" if code == 0 else "failed",
            exit_code=code,
            error=None if code == 0 else f"exited with code {code}",
        )

    def cancel(self, run_id: str) -> bool:
        """SIGTERM the run's whole process group. Returns True if a live process
        was signalled. Escalation to SIGKILL is left to the OS + the child's own
        timeout handling; for a local tool SIGTERM to the group is sufficient and
        lets the child clean up its worktrees."""
        with self._lock:
            entry = self._procs.get(run_id)
        if entry is None:
            return False
        proc, pgid = entry
        if proc.poll() is not None:
            return False  # already exited
        self._registry.update(run_id, status="cancelled")
        try:
            if pgid is not None:
                os.killpg(pgid, signal.SIGTERM)
            else:
                proc.send_signal(signal.SIGTERM)
        except (ProcessLookupError, OSError):
            return False
        return True


__all__ = ["Launcher"]
