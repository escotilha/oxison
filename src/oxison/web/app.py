"""FastAPI app factory + ``serve`` entrypoint for the oxison web app.

This module is the only one that imports ``fastapi``/``uvicorn``; it is reached
only via ``cmd_serve`` (lazy import), so the oxison core keeps ``dependencies =
[]``. The app:

* serves the pre-built SPA (mounted as static files), injecting the per-process
  loopback token into ``index.html`` so the real page can authenticate mutations;
* exposes a small read-mostly API: list/launch/cancel runs, snapshot a run's
  manifest, snapshot a build's read-only ``state.db``, and list/read artifacts;
* guards every *mutating* endpoint with the loopback token (CSRF defense).

Binds ``127.0.0.1`` only. The build *launcher* (Phase 5) is not wired here yet —
builds are observable (read-only monitor) but not launchable from the UI in this
phase.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from ..config import DEFAULT_OUTPUT_DIRNAME
from .artifacts import ArtifactError, list_artifacts, read_artifact
from .launcher import Launcher
from .models import IdeateRequest, PlanRequest, RunRequest
from .readers import read_build_state, read_manifest
from .registry import RunRegistry
from .security import TOKEN_HEADER, TokenGuard, mint_token

_STATIC_DIR = Path(__file__).parent / "static"


def _resolved_output_dir(raw: str | None) -> Path:
    """Mirror ``config.build_run_config``: default to ``./oxison-output``."""
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.cwd() / DEFAULT_OUTPUT_DIRNAME).resolve()


def create_app(*, token: str | None = None) -> FastAPI:
    """Build the FastAPI app. ``token`` is the loopback CSRF token (minted if
    not supplied — tests pass a known one)."""
    token = token or mint_token()
    guard = TokenGuard(token)
    registry = RunRegistry()
    launcher = Launcher(registry)
    cwd_root = Path.cwd().resolve()

    app = FastAPI(title="oxison", docs_url=None, redoc_url=None)

    def require_token(x_oxison_token: str | None = Header(default=None)) -> None:
        if not guard.verify(x_oxison_token):
            raise HTTPException(status_code=403, detail="missing or invalid loopback token")

    def allowed_roots() -> set[Path]:
        # cwd + every dir the server has launched a run into.
        roots = {cwd_root}
        roots |= {Path(d) for d in registry.known_output_dirs()}
        return roots

    # ---- runs --------------------------------------------------------------
    @app.get("/api/runs")
    def api_list_runs() -> dict[str, Any]:
        return {"runs": [r.public() for r in registry.list()]}

    @app.get("/api/runs/{run_id}")
    def api_get_run(run_id: str) -> dict[str, Any]:
        rec = registry.get(run_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="no such run")
        manifest = read_manifest(Path(rec.output_dir))
        return {"run": rec.public(), "manifest": manifest}

    def _launch(kind: str, args: list[str], *, target: str, output_dir: Path,
                repo: str | None = None) -> dict[str, Any]:
        if registry.has_active_output_dir(str(output_dir)):
            raise HTTPException(
                status_code=409,
                detail=f"a run is already active for output dir: {output_dir}",
            )
        rec = registry.create(
            kind=kind,  # type: ignore[arg-type]
            command=["oxison", *args],
            target=target,
            output_dir=str(output_dir),
            started_at=datetime.now(UTC).isoformat(),
            repo=repo,
        )
        launcher.launch(rec.run_id, args)
        return {"run": rec.public()}

    @app.post("/api/runs/run", dependencies=[Depends(require_token)])
    def api_run(req: RunRequest) -> dict[str, Any]:
        out = _resolved_output_dir(req.output_dir)
        return _launch("run", req.argv(), target=req.target, output_dir=out)

    @app.post("/api/runs/plan", dependencies=[Depends(require_token)])
    def api_plan(req: PlanRequest) -> dict[str, Any]:
        out = _resolved_output_dir(req.output_dir)
        return _launch("plan", req.argv(), target=req.comprehension, output_dir=out)

    @app.post("/api/runs/ideate", dependencies=[Depends(require_token)])
    def api_ideate(req: IdeateRequest) -> dict[str, Any]:
        if not req.has_input():
            raise HTTPException(
                status_code=422,
                detail="ideate needs at least one input (brief, brief_file, add, sources, or url)",
            )
        out = _resolved_output_dir(req.output_dir)
        return _launch("ideate", req.argv(), target="(greenfield)", output_dir=out)

    @app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(require_token)])
    def api_cancel(run_id: str) -> dict[str, Any]:
        rec = registry.get(run_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="no such run")
        killed = launcher.cancel(run_id)
        return {"cancelled": killed, "run": (registry.get(run_id) or rec).public()}

    # ---- builds (read-only monitor; launcher is Phase 5) -------------------
    @app.get("/api/builds/{run_id}")
    def api_build_state(run_id: str) -> dict[str, Any]:
        rec = registry.get(run_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="no such run")
        repo = rec.repo
        if repo is None:
            raise HTTPException(status_code=400, detail="run has no associated repo")
        state = read_build_state(Path(repo))
        return {"run": rec.public(), "build": state}

    # ---- artifacts (read-only viewer) --------------------------------------
    @app.get("/api/artifacts")
    def api_list_artifacts(dir: str) -> dict[str, Any]:
        try:
            return list_artifacts(dir, allowed_roots())
        except ArtifactError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

    @app.get("/api/artifacts/read")
    def api_read_artifact(dir: str, name: str) -> dict[str, Any]:
        try:
            return read_artifact(dir, name, allowed_roots())
        except ArtifactError as exc:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc

    @app.get("/api/config")
    def api_config() -> dict[str, Any]:
        # The SPA reads its token from the injected index.html, not here; this
        # exposes only non-secret defaults useful to the UI.
        return {"cwd": str(cwd_root), "default_output_dirname": DEFAULT_OUTPUT_DIRNAME}

    # ---- static SPA + token injection --------------------------------------
    _mount_spa(app, token)
    return app


def _mount_spa(app: FastAPI, token: str) -> None:
    """Serve the pre-built SPA, injecting the loopback token into index.html.

    Falls back to a tiny placeholder page when the bundle isn't present (dev
    before the first ``pnpm build``), so ``serve`` is still useful for API work.
    """
    index = _STATIC_DIR / "index.html"

    @app.get("/", response_class=HTMLResponse)
    def spa_root() -> HTMLResponse:
        if index.is_file():
            html = index.read_text(encoding="utf-8")
            # Inject the token as a meta tag the SPA reads on boot.
            tag = f'<meta name="oxison-token" content="{token}">'
            html = html.replace("</head>", f"  {tag}\n</head>", 1)
            return HTMLResponse(html)
        return HTMLResponse(_PLACEHOLDER_HTML.format(token_header=TOKEN_HEADER))

    if _STATIC_DIR.is_dir():
        # Mount the rest of the bundle (assets) under /assets etc. The catch-all
        # index above handles "/"; static handles hashed asset files.
        app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")


_PLACEHOLDER_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>oxison</title></head>
<body style="font-family: system-ui; max-width: 40rem; margin: 4rem auto;">
<h1>oxison serve</h1>
<p>The API is running. The frontend bundle isn't built yet — run
<code>pnpm --dir frontend build</code> to populate <code>src/oxison/web/static/</code>.</p>
<p>Mutating endpoints require the <code>{token_header}</code> header.</p>
</body></html>"""


def serve(*, host: str = "127.0.0.1", port: int = 8000) -> int:
    """Run the web app with uvicorn. Loopback-only by default.

    Prints the URL + the loopback token (the operator may need it for manual API
    calls; the served SPA gets it injected automatically).
    """
    if host not in ("127.0.0.1", "localhost", "::1"):
        # Refuse a non-loopback bind: the whole safety model (CSRF token, no
        # auth, can launch money-spending work) assumes loopback-only.
        print(
            f"oxison serve: refusing to bind non-loopback host {host!r} — "
            "the web app is loopback-only by design.",
        )
        return 2
    # uvicorn is part of the [web] extra; importing it here (not at module top)
    # means a missing extra surfaces as an ImportError that cmd_serve catches and
    # turns into the install hint — consistent with the `from .web import serve`
    # guard. (fastapi can be present via the dev env while uvicorn isn't.)
    import uvicorn

    token = mint_token()
    app = create_app(token=token)
    print(f"→ oxison serve on http://{host}:{port}")
    print(f"  loopback token (for manual API calls): {token}")
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


__all__ = ["create_app", "serve"]
