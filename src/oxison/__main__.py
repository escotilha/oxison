"""``python -m oxison`` entrypoint.

Lets the package be invoked as a module (``python -m oxison run …``), which the
web launcher relies on to re-invoke the *installed* oxison in this environment
without depending on a console script being on ``PATH``.
"""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
