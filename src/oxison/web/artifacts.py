"""Read-only artifact listing + reading, path-confined to allowed roots.

The viewer reads files from an ``oxison-output/`` dir, so the request carries a
directory and a filename. Both are attacker-influenced (they come over HTTP), so
every access is **confined** two ways:

1. the requested dir must resolve under one of the server's *allowed roots*
   (the cwd it was started in, plus any ``output_dir`` it has launched a run
   into) — so the viewer can't be pointed at ``/etc`` or ``~/.ssh``;
2. the requested filename must resolve to a path *inside* that dir (no ``..``
   traversal escaping it).

Both checks use ``Path.resolve()`` + ``is_relative_to`` — symlink-safe because
``resolve()`` collapses links before the containment test.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

#: Artifacts the viewer knows how to render, with a coarse type the UI keys on.
KNOWN_ARTIFACTS: dict[str, str] = {
    "PRODUCT.md": "markdown",
    "MANUAL.md": "markdown",
    "STACK.md": "markdown",
    "COMPREHENSION.md": "markdown",
    "ROADMAP.md": "markdown",
    "ROADMAP-ANALYSIS.md": "markdown",
    "SECURITY-NOTES.md": "markdown",
    "README.md": "markdown",
    "roadmap.json": "json",
    "repomap.json": "json",
    "comprehension.json": "json",
    ".oxison-run.json": "json",
}

#: Read cap — artifacts are docs/JSON, not blobs. Guards against a symlink to a
#: huge file slipping past the containment checks.
_MAX_BYTES = 8 * 1024 * 1024


class ArtifactError(ValueError):
    """Raised on a disallowed dir, traversal attempt, or unreadable artifact.

    Carries an HTTP ``status`` so the API layer maps it without a big if-chain.
    """

    def __init__(self, message: str, *, status: int = 400):
        super().__init__(message)
        self.status = status


def _confine_dir(raw_dir: str, allowed_roots: set[Path]) -> Path:
    """Resolve ``raw_dir`` and assert it sits under an allowed root."""
    target = Path(raw_dir).expanduser().resolve()
    if not any(target == root or target.is_relative_to(root) for root in allowed_roots):
        raise ArtifactError(f"directory not in an allowed root: {raw_dir}", status=400)
    if not target.is_dir():
        raise ArtifactError(f"not a directory: {raw_dir}", status=404)
    return target


def list_artifacts(raw_dir: str, allowed_roots: set[Path]) -> dict[str, Any]:
    """List the known artifacts present in ``raw_dir`` (confined)."""
    target = _confine_dir(raw_dir, allowed_roots)
    present = [
        {"name": name, "type": kind, "size": (target / name).stat().st_size}
        for name, kind in KNOWN_ARTIFACTS.items()
        if (target / name).is_file()
    ]
    return {"dir": str(target), "artifacts": present}


def read_artifact(raw_dir: str, name: str, allowed_roots: set[Path]) -> dict[str, Any]:
    """Read one artifact's text (confined + traversal-checked)."""
    target = _confine_dir(raw_dir, allowed_roots)
    # Resolve the file and assert it stays inside the (already-allowed) dir.
    path = (target / name).resolve()
    if not (path == target or path.is_relative_to(target)):
        raise ArtifactError(f"path escapes its directory: {name}", status=400)
    if path.parent != target:
        # name like "sub/file" or "../x" — only direct children are served.
        raise ArtifactError(f"only direct files are served: {name}", status=400)
    if not path.is_file():
        raise ArtifactError(f"artifact not found: {name}", status=404)
    if path.stat().st_size > _MAX_BYTES:
        raise ArtifactError(f"artifact too large: {name}", status=413)
    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        "name": name,
        "type": KNOWN_ARTIFACTS.get(name, "text"),
        "content": text,
    }


__all__ = ["ArtifactError", "KNOWN_ARTIFACTS", "list_artifacts", "read_artifact"]
