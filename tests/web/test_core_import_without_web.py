"""The load-bearing zero-dependency invariant.

``import oxison.cli`` (the core entrypoint) must NOT import fastapi/uvicorn —
those live behind the ``[web]`` extra and are lazy-imported only inside
``cmd_serve``. This test asserts the core import path stays clean so the core
keeps ``dependencies = []``.
"""

from __future__ import annotations

import subprocess
import sys


def test_core_import_does_not_pull_fastapi() -> None:
    # Run in a fresh interpreter so an already-imported fastapi (from the dev
    # env, where it IS installed for testing) can't mask a leak — we assert the
    # module simply isn't imported as a side effect of importing the core.
    code = (
        "import oxison.cli, sys; "
        "assert 'fastapi' not in sys.modules, 'core import leaked fastapi'; "
        "assert 'uvicorn' not in sys.modules, 'core import leaked uvicorn'; "
        "print('clean')"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    assert "clean" in out.stdout


def test_serve_without_extra_gives_install_hint() -> None:
    # Simulate the extra being absent by making the import fail, and assert
    # cmd_serve returns 2 with the install hint rather than a traceback.
    import argparse

    from oxison import cli

    code = (
        "import sys, argparse\n"
        # Simulate the missing extra by making uvicorn unimportable — the
        # realistic signal (fastapi may be present via dev, uvicorn is the part
        # cmd_serve must still degrade on). cmd_serve should return 2 + hint.
        "import builtins; _orig = builtins.__import__\n"
        "def _blocked(name, *a, **k):\n"
        "    if name == 'uvicorn' or name.startswith('uvicorn.'):\n"
        "        raise ImportError('no web extra')\n"
        "    return _orig(name, *a, **k)\n"
        "builtins.__import__ = _blocked\n"
        "from oxison.cli import cmd_serve\n"
        "ns = argparse.Namespace(host='127.0.0.1', port=8000)\n"
        "rc = cmd_serve(ns)\n"
        "assert rc == 2, rc\n"
        "print('hinted')"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    assert "hinted" in out.stdout
    # Sanity that the symbol exists in this interpreter too.
    assert hasattr(cli, "cmd_serve")
    _ = argparse  # keep import meaningful for linters
