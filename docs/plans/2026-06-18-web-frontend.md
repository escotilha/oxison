# Plan — oxison web frontend (`oxison serve`)

**Date:** 2026-06-18
**Author:** Claude Code (planning session)
**Status:** Draft — awaiting approval before implementation

## Goal

Add a **full local web app** to oxison: launch + monitor `run`/`plan`/`ideate`/`build`
and browse historical outputs, served by `oxison serve` (FastAPI backend +
Vite/React frontend), living **in this repo** as a monorepo.

This is a *new product surface* — oxison today is a pure CLI with
`dependencies = []` and no web layer. The plan's central discipline is to add that
surface **without compromising the two things that make oxison oxison**: its
zero-dependency core and its read-only/sandboxed safety model.

## Non-negotiable design constraints (the guardrails this plan is built around)

These are derived from the codebase, not preferences. Violating any one of them is a
plan failure, not a tradeoff.

1. **Keep the core zero-dependency.** `pyproject.toml` declares `dependencies = []`
   deliberately (see the `manifest.py` docstring: "deliberately a flat JSON file,
   not a SQLite DB — oxison is a single bounded pipeline"). Web deps
   (`fastapi`, `uvicorn`) go behind an **optional `oxi-son[web]` extra**, lazy-imported
   inside `cmd_serve` — exactly like the `pdf`/`pptx`/`docx` source adapters already
   are. No web import may enter the core import path (`oxison.cli` top level,
   `pipeline`, `engine`, …). A test asserts `import oxison.cli` works with the web
   extra absent.

2. **Subprocess-per-run is the spine.** The web layer **never imports the pipeline
   to run it in-process.** Each `run`/`plan`/`ideate`/`build` is launched as a
   child `oxison …` subprocess. The deciding constraint is **cancellation**: a build
   is long-running and spawns its own `claude -p` children with process-group
   isolation (`engine/dispatch.py`); an in-process `asyncio` task cannot reliably
   tear those down, but killing the child's process group can. Subprocess also keeps
   zero coupling to internal `RunConfig`/`RunManifest` construction (stamped at the
   CLI boundary) and means a hung run can never take down the server.

3. **Observe progress via on-disk state, never IPC.** The progress sources already
   exist and are built for external observation:
   - **Runs:** `.oxison-run.json` manifest — written atomically (`os.replace`),
     8 steps each with `status`/`cost_usd`/`artifact`/`error`. Poll it (~1 s).
   - **Build:** `oxison-build/state.db` — SQLite, WAL, mode `0644`. Open a **separate
     read-only** connection and call the existing read methods
     (`status_counts()`, `all_tasks()`). No core changes, no IPC.
   - SSE / stdout streaming is a **later enhancement (Phase 6)**, not v1.

4. **The build-trigger endpoint is a real safety surface.** It spawns code-writing,
   money-spending work. The safety story is first-class, not "localhost is fine":
   - **Bind `127.0.0.1` only**, never `0.0.0.0`.
   - **CSRF defense even on loopback** — a browser page on any origin can POST to
     `localhost`. Every *mutating* endpoint requires a per-process loopback token in
     a custom header (`X-Oxison-Token`), which forces a CORS preflight and blocks
     drive-by form POSTs. The token is minted at `serve` startup and injected into
     the served `index.html`.
   - **`build` defaults to `--dry-run`.** Launching a *writing* build requires an
     explicit confirm flag in the request body.
   - The three guardrails (`--max-ticks`, `--budget-ceiling-usd`,
     `--no-progress-ticks`) are **first-class required-ish inputs** in the build
     launcher UI, pre-filled with safe defaults.
   - **`--no-sandbox` is gated behind a loud, explicit opt-in** (separate checkbox
     with a warning, never a default).

5. **The web layer owns one piece of net-new state: a run registry.** The core has no
   concept of "active runs across repos." The server keeps an in-memory registry
   (`run_id → {command, target, output_dir, pid, status, started_at}`), so it can
   list/cancel runs and refuse to start two runs writing the same `output_dir`. This
   registry is intentionally **not** persisted in v1 (a server restart forgets
   in-flight runs — acceptable for a local single-user tool; persistence is Phase 6).

6. **Frontend ships pre-built.** The Vite bundle is committed/packaged as
   `package-data` so `pip install oxi-son[web]` works **with no Node toolchain**. The
   Node toolchain is a dev-time dependency only.

## Architecture

```
┌─ browser (127.0.0.1:8000) ─────────────────────────────┐
│  Vite/React SPA  ── Tailwind + shadcn/ui + Lucide,      │
│                     Zustand store, polls the API        │
└───────────────┬────────────────────────────────────────┘
                │  HTTP (loopback only) + X-Oxison-Token on mutations
┌───────────────▼─ oxison serve (FastAPI, [web] extra) ───┐
│  • GET  /api/runs                 list registry         │
│  • POST /api/runs                 launch run/plan/ideate │
│  • POST /api/builds               launch build (guarded) │
│  • GET  /api/runs/{id}            manifest snapshot      │
│  • GET  /api/builds/{id}          state.db snapshot (RO) │
│  • POST /api/runs/{id}/cancel     kill process group     │
│  • GET  /api/artifacts?dir=…      list + read artifacts  │
│  • static mount → pre-built SPA                          │
│                                                          │
│  RunRegistry (in-mem)   Launcher (subprocess + pgid)     │
└───────────────┬────────────────────────────────────────┘
                │  argv-form subprocess (never shell)
        ┌───────▼────────┐   observes  ┌──────────────────┐
        │ oxison run/…    │ ─ writes ─▶ │ .oxison-run.json │
        │ oxison build    │ ─ writes ─▶ │ state.db (WAL)   │
        └────────────────┘             └──────────────────┘
```

The server **reads** the same files the CLI writes; it **launches** the CLI as a
child. No shared mutable in-process state with the pipeline.

## API surface = the CLI flag surface (verified)

Every launcher request body maps 1:1 to flags I read in `cli.py` + `config.py`. This
is the contract — no invented fields.

| Endpoint | Maps to | Key body fields (from the verified flag surface) |
|---|---|---|
| `POST /api/runs` (kind=run) | `oxison run` | `target` (req), `output_dir`, `model`, `provider`, `max_budget_usd`, `chunk_threshold`, `max_concurrency`, `resume`, `add[]`, `sources`, `ocr`, `bare` |
| `POST /api/runs` (kind=plan) | `oxison plan` | `comprehension` (req), `output_dir`, `repo`, `answers_file`, `max_tasks`, `relevance_min_score`, `model`, `provider` |
| `POST /api/runs` (kind=ideate) | `oxison ideate` | `brief`/`brief_file` (≥1 input req), `add[]`, `sources`, `url[]`, `output_dir`, `answers_file`, `max_tasks`, `model`, `provider` |
| `POST /api/builds` | `oxison build` | `roadmap` (req), `repo` (req), `dry_run` (**default true**), `max_ticks`, `budget_ceiling_usd`, `max_workers`, `no_progress_ticks`, `worker_budget_usd`, `no_sandbox` (gated), `sandbox_layer`, `integrate`, `no_memory`, `provider` |

**Secrets are never accepted over the API.** `--api-key`/`--stt-key` are *not* request
fields. The server inherits the operator's environment + the host Claude Code OAuth
login + oxison's own keychain (`oxison auth`), exactly as the CLI does. This avoids
keys transiting the browser/loopback boundary at all.

## Repo layout (monorepo)

```
oxison/
├── src/oxison/
│   ├── web/                 # NEW — the [web] extra; nothing here imported by core
│   │   ├── __init__.py
│   │   ├── app.py           # FastAPI app factory
│   │   ├── registry.py      # RunRegistry (in-mem run/build registry)
│   │   ├── launcher.py      # subprocess launch + process-group kill
│   │   ├── readers.py       # manifest + state.db read-only snapshotters
│   │   ├── security.py      # loopback-token mint + verify dependency
│   │   └── static/          # pre-built Vite bundle (package-data)
│   └── cli.py               # + cmd_serve (lazy-imports oxison.web)
├── frontend/                # NEW — dev-time only (pnpm, not shipped as source)
│   ├── package.json         # pnpm; Vite + React + TS
│   ├── src/                 # Tailwind + shadcn/ui + Lucide; Zustand store
│   └── ...                  # build → src/oxison/web/static/
├── pyproject.toml           # + [project.optional-dependencies] web = [fastapi, uvicorn]
│                            # + [tool.setuptools.package-data] oxison.web/static
└── docs/plans/2026-06-18-web-frontend.md
```

## Phases (risk-ascending — each ships value, each has observable acceptance criteria)

### Phase 1 — Scaffold + `oxison serve` (loopback, empty app)
**Work:** `[web]` extra in `pyproject.toml`; `oxison.web.app` FastAPI factory;
`cmd_serve` in `cli.py` lazy-importing `oxison.web` with a clean "install
`oxi-son[web]`" error when absent; bind `127.0.0.1` default; static mount of an
(initially placeholder) bundle; loopback-token mint in `security.py`.
**Acceptance (checkable end-states):**
- `import oxison.cli` succeeds in an env **without** the web extra (test asserts it).
- `oxison serve` with the extra installed serves `http://127.0.0.1:8000` returning 200.
- `oxison serve` **without** the extra exits non-zero with the install hint (test).
- A request to any `/api/*` mutation without `X-Oxison-Token` returns 403 (test).
- `ruff check src && mypy src && pytest -q` green.

### Phase 2 — Artifact viewer (read-only, zero process control)
**Work:** `GET /api/artifacts?dir=…` lists an `oxison-output/` dir and reads a named
artifact (path-confined to the dir; no traversal). Frontend renders `PRODUCT/MANUAL/
STACK.md` (markdown), `roadmap.json` (task cards), `repomap.json`, `comprehension.json`,
and the `.oxison-run.json` manifest (step table w/ cost).
**Acceptance:**
- Pointing the viewer at `examples/oxison-self/` renders all five markdown docs.
- Pointing it at `examples/ideate-standup/` renders PRODUCT + ROADMAP.
- A `dir` outside an allowed root, or a `..` traversal, returns 400 (test).
- No endpoint in this phase can launch or mutate anything (review gate).

### Phase 3 — Run launcher + manifest-poll progress (`run`/`plan`/`ideate`)
**Work:** `POST /api/runs` validates the body against the verified flag surface,
refuses a colliding `output_dir` (registry check), launches the `oxison` subprocess in
its own process group, registers it. `GET /api/runs/{id}` returns a manifest snapshot
via `readers.py`. Frontend launcher form (per command) + live step/cost progress by
polling the manifest (~1 s). `POST /api/runs/{id}/cancel` kills the process group.
**Acceptance:**
- Launching `run` against a small real repo drives the step table
  pending→running→done and shows per-step cost from the manifest.
- A second `run` to the same `output_dir` is rejected with a clear error (test).
- Cancel terminates the child **and its process group** (no orphaned `claude -p`;
  verified by checking no child pids survive — `verification-cadence.md` fresh-process
  check).
- Registry lists active + finished runs with correct terminal status.

### Phase 4 — Build monitor (read-only `state.db` view)
**Work:** `GET /api/builds/{id}` opens a **read-only** connection to the run's
`oxison-build/state.db` and returns `status_counts()` + `all_tasks()` (typed). Frontend
renders the task board (planned/dispatched/merged/failed), per-task
dependencies/acceptance/failure-class, and live counts.
**Acceptance:**
- Against a `state.db` produced by a real (or `--dry-run`) build, the board shows the
  correct task states and counts.
- The connection is provably read-only (opened with a read-only URI; a write attempt
  raises — test).
- Reading the DB while a build is mid-write does not error (WAL concurrent read — test).

### Phase 5 — Build launcher (the guarded surface)
**Work:** `POST /api/builds` with the full safety story from constraint #4:
`dry_run` defaults true; a *writing* build needs explicit `confirm: true`; the three
guardrails are required-ish UI inputs with safe defaults; `no_sandbox` is a separate
gated opt-in with a warning. Launch as subprocess (process group), register, monitor
via Phase 4.
**Acceptance:**
- Default build launch is `--dry-run` (no workers spawned — assert via the dry-run
  plan output, not a real write).
- A writing build without `confirm: true` is rejected (test).
- `no_sandbox` requires its explicit opt-in flag; absent it, the build runs sandboxed
  (assert the launched argv).
- Guardrail values from the form appear verbatim in the launched argv (test).

### Phase 6 — (Optional, post-MVP) streaming + persistence
SSE/stdout streaming of run progress; persisted run history (so a server restart
remembers past runs); resume UX for `--resume`. Explicitly out of MVP scope; listed so
the architecture above doesn't preclude it (it doesn't — the registry + readers
generalize).

## What I will NOT do (scope fences)

- **No changes to the core pipeline/engine to support the web layer.** If the web layer
  needs something the core doesn't expose, it reads on-disk state or shells out — it
  does not refactor `pipeline.py`/`engine/` for the UI. (If a genuinely-shared
  read helper emerges, that's a separate, reviewed change.)
- **No auth/multi-user/remote-access.** Loopback-only, single operator. Binding to a
  non-loopback interface is out of scope and would reopen the entire safety surface.
- **No secrets over the wire.** Covered above — the server inherits the operator's auth.
- **No Node at install/runtime.** Pre-built bundle only.

## Stack (aligned to documented prefs)

- **Backend:** FastAPI + uvicorn (behind `[web]` extra), Python ≥ 3.11, `mypy --strict`
  + `ruff` clean like the rest of the repo.
- **Frontend:** pnpm, Vite + React + TypeScript, Tailwind + shadcn/ui + Lucide, Zustand
  store, Vitest (unit) + Playwright (E2E for the launcher/viewer flows).

## Open questions for approval

1. **Default port** — `8000` assumed; confirm or pick another.
2. **Allowed artifact roots** — Phase 2 confines reads to an allow-list of dirs. Default
   to "cwd and any `output_dir` the server has launched"? Or a configurable
   `--artifact-root`?
3. **Phase 6 in or out of this effort?** Plan treats it as optional/post-MVP.
4. **Build launcher in v1?** It's the highest-risk surface. Option to ship Phases 1–4
   first (everything read-only + the safe run launcher), then do Phase 5 as a
   follow-on once 1–4 are proven.
