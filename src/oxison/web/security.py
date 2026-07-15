"""Loopback CSRF guard for mutating endpoints.

``oxison serve`` binds to ``127.0.0.1`` only — but a web page on *any* origin can
still issue a cross-origin ``POST`` to ``http://127.0.0.1:<port>`` from the
operator's browser (a classic loopback-CSRF / "drive-by localhost" attack). The
endpoints that *launch* work (and therefore spend money / write code) must be
unreachable that way.

The defense is a per-process secret token that the operator's served page knows
and a foreign page does not:

* a random token is minted once at ``serve`` startup and injected into the
  served ``index.html`` (so the real SPA always has it);
* every *mutating* endpoint requires it in the ``X-Oxison-Token`` header.

Requiring a **custom header** is itself load-bearing: a custom header forces the
browser to send a CORS preflight, which a cross-origin page cannot satisfy
(there is no permissive ``Access-Control-Allow-Headers`` for it) — so a drive-by
form/`fetch` POST never reaches the handler. The token value is the second line
of defense if the header somehow rides along. Read-only ``GET`` endpoints don't
need the token (they reveal local state but cannot launch anything).
"""

from __future__ import annotations

import secrets

#: The header the served SPA sends on every mutating request. (This is the
#: header *name*, not a secret — S105 is a false positive here.)
TOKEN_HEADER = "X-Oxison-Token"  # noqa: S105


def mint_token() -> str:
    """A fresh, URL-safe loopback token for this ``serve`` process."""
    return secrets.token_urlsafe(32)


class TokenGuard:
    """Verifies the loopback token on mutating requests.

    Constructed once with the process token; used as a FastAPI dependency on
    every ``POST`` route. Comparison is constant-time so a timing side-channel
    can't be used to recover the token byte by byte.
    """

    def __init__(self, token: str):
        self._token = token

    def verify(self, supplied: str | None) -> bool:
        if not supplied:
            return False
        return secrets.compare_digest(supplied, self._token)


__all__ = ["TOKEN_HEADER", "TokenGuard", "mint_token"]
