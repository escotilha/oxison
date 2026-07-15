"""oxison web — the optional local web app (the ``oxi-son[web]`` extra).

Nothing in this package is imported by the oxison core (``cli`` top level,
``pipeline``, ``engine``). It is reached only by ``cmd_serve``, which
lazy-imports ``oxison.web`` so the core keeps ``dependencies = []`` and a plain
``import oxison.cli`` works whether or not ``fastapi``/``uvicorn`` are installed.

The web layer never runs the pipeline in-process. It launches ``oxison …`` as a
subprocess (its own process group, so a build's ``claude -p`` children can be
torn down on cancel) and observes progress by reading the on-disk state the CLI
already writes atomically: the ``.oxison-run.json`` manifest and the
``oxison-build/state.db`` taskstore (opened read-only).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Give type-checkers the real signatures without importing fastapi at
    # runtime-import time (the whole point of the lazy __getattr__ below).
    from .app import create_app as create_app
    from .app import serve as serve

__all__ = ["create_app", "serve"]


def __getattr__(name: str) -> object:
    # Lazy re-export so ``from oxison.web import create_app`` works without
    # importing ``app`` (and therefore fastapi) at package-import time. The
    # core never touches this package, but a test that imports it shouldn't
    # eagerly pull fastapi either until it asks for a symbol that needs it.
    if name in __all__:
        from . import app as _app

        return getattr(_app, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
