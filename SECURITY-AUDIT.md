# Oxison Security Audit Report

> **✅ RESOLUTION STATUS — ALL FINDINGS CLOSED (2026-06-18)**
>
> Every finding below has been remediated on `main` or dispositioned with rationale.
> Remediation was driven collaboratively by the overseer engine + an interactive
> Claude Code session, each fix shipped as a reviewed PR (worktree → PR →
> independent self-review → auto-merge on green; never direct-to-main).
>
> | # | Finding | Sev | Status | PR(s) |
> |---|---|---|---|---|
> | 1 | Unpinned claude-code CLI | High | ✅ RESOLVED | #51 |
> | 2 | `--api-key`/`--stt-key` argv exposure | High | ✅ RESOLVED (mitigated) | #48 docs/steer; runtime-scrub #53 **rejected as no-op** — see note |
> | 3 | OCR dynamic-import RCE | High | ✅ RESOLVED | #47 (warning) + **#50** (actual fix) |
> | 4 | Incomplete protected paths | Med | ✅ RESOLVED | #45 |
> | 5 | Direct-build roadmap bypass | Med | ✅ RESOLVED | #49 |
> | 6 | L2 container resource limits | Med | ✅ RESOLVED | #54 |
> | 7 | Loose parser pins + DoS caps | Med | ✅ RESOLVED | #43/#46 (pins) + #55 (pre-parse size cap) |
> | 8 | Worker log size cap | Low | ✅ RESOLVED | #52 |
> | 9 | Docker image hardening | Low | ✅ RESOLVED | folded into #51 |
> | 10 | Unused PyYAML | Low | ✅ RESOLVED | #42 |
> | 11 | `--stt-key` argv | Low | ✅ RESOLVED | covered by F2 disposition (#48) |
>
> **F2 note:** the env-var steer (#48) is the real mitigation — `--api-key` is
> flagged DANGER in help and users are pointed to `OXISON_API_KEY`/
> `ANTHROPIC_API_KEY`, which never touch argv. A proposed `sys.argv` scrub (#53)
> was **independently reviewed and rejected**: mutating Python's `sys.argv` list
> does NOT touch the kernel argv region that `ps`/`/proc/self/cmdline`/core dumps
> read (verified with `ps -o args=`), so it would have given false assurance. The
> residual flag-on-argv exposure is a documented known limitation; the supported
> path is the env var.
>
> *Original audit text preserved below for the evidence trail.*

---

**Date:** 2026-06-15
**Auditor:** Grok 4.3 (full manual review + security-agent subagent swarm + automated scanners)
**Scope:** Full codebase at /Users/psm2/code/oxison (src/, tests/, docker/, pyproject.toml, skills/, examples/oxison-self/, docs/)
**Methodology:**
- Static pattern searches (grep for eval/exec/shell=True/pickle/yaml.load/secrets/argv)
- Dependency SCA: pip-audit on uv-exported reqs (runtime, dev, sources extras) — clean
- Secret scanning: gitleaks detect (17 commits, ~865KB) — no leaks
- Linters: ruff --select S (bandit rules) + full ruff check (intentional ignores only), mypy strict (clean)
- Test verification: pytest on platform_hardening + gates + protected + oxipensa_gate (69/69 pass)
- Deep code review of all security-critical paths (subprocess, auth, sandbox L1/L2, protected/gates, sources/web+recording+ocr, SQLite, Docker, ingest, dispatch/loop)
- Independent security-agent subagent (66 tool calls, 271s, adversarial review)
- Cross-check against existing SECURITY.md and examples/oxison-self/SECURITY-NOTES.md
- Threat model alignment (untrusted repo + malicious sources/roadmaps + prompt injection + supply chain)

**Overall Posture:** Strong by design. Core invariants (read-only workers structurally limited at argv level to Read/Glob/Grep; build workers behind worktree + srt/container + grader + guardrails) are mechanically enforced, tested, and effective.

**Summary of Findings (from combined reviews):**
0 Critical / 3 High / 5 Medium / 5 Low / 2 Info

---

## High Severity

### 1. Unpinned + known-vulnerable Claude Code CLI dependency (supply chain / RCE risk via binary)
**✅ RESOLVED — PR #51.** claude-code pinned to an explicit version in `docker/oxfaz-worker/Dockerfile`; version surfaced/logged at preflight; Docker image hardening (F9) folded in. Treat as a first-class, deliberately-re-pinned dependency.

**Files:** `docker/oxfaz-worker/Dockerfile:20`, `src/oxison/engine/container.py:85` (build_run_argv), `src/oxison/dispatch.py` (build_argv), preflight checks, README install docs.

**Evidence:** Dockerfile installed `@anthropic-ai/claude-code` with no `@x.y.z` or digest; host path discovered via `shutil.which` + version string only, no pin/hash/signature. The `claude -p` binary is the only execution surface for both read-only and write workers; a vuln in claude affects every oxison user, and the binary parses untrusted repo files before oxison-level controls apply.

**Recs (done):** pin explicit version + document update process; log/verify exact version at preflight; monitor advisories; surface the binary risk in SECURITY.md.

### 2. `--api-key` (and `--stt-key`) exposed in parent process argv
**✅ RESOLVED (mitigated) — PR #48; #53 rejected.** Help text now flags `--api-key`/`--stt-key` as DANGER and steers to `OXISON_API_KEY`/`ANTHROPIC_API_KEY` (env vars never hit argv) — the real mitigation. A `sys.argv`-scrub patch (#53) was independently reviewed and **rejected as a no-op**: rewriting Python's `sys.argv` list does not alter the kernel argv region `ps`/`/proc/self/cmdline`/core dumps read. Residual flag exposure is a documented known limitation; env var is the supported path.

**Files:** `src/oxison/cli.py` (`--api-key`/`--stt-key` add_argument across subparsers), `src/oxison/config.py:112`, `dispatch.py:256`.

**Evidence:** `argparse` stored the raw key in `sys.argv` for the parent process lifetime — visible to `ps aux`, shell history, CI logs, shared-host users, core dumps. Child workers receive the key via `env` (correct); the parent exposure was the gap.

### 3. Unsafe dynamic import / RCE via optional OCR adapter (`--ocr`)
**✅ RESOLVED — PR #47 (warning) + PR #50 (fix).** The exploitable import was replaced: `_load_ocr_service` now resolves `document_extraction` via `importlib.machinery.PathFinder.find_spec` against a **trusted** path list (CWD-relative entries stripped), **fails closed** on a spec with no on-disk origin, and rejects any origin at/under CWD — never importing untrusted code to inspect it. Independently adversarially reviewed (5 bypass vectors tested: top-level-via-`""`, abs/rel subdir-on-path, `__file__`-None, symlink→cwd — all blocked; legit site-packages install still loads; ingest confirmed sequential so no TOCTOU). 4 regression tests assert the planted payload never executes.

**Files:** `src/oxison/sources/ocr.py:38` (was `from src.document_extraction import ...`), `ingest.py`, `pipeline.py`, `cli.py` (`--ocr`).

**Evidence:** Lazy `from src.document_extraction import ...` resolved `src` via `sys.path` (CWD/invocation dir first). oxison ingests files from attacker-controlled target repos, so a planted `src/document_extraction.py` (or top-level shape) under CWD/`--sources` would import + execute in the **unsandboxed host process** during deterministic ingest — RCE before any AI worker, sandbox, or budget gate.

---

## Medium Severity

### 4. Incomplete protected paths (missing lockfiles + CI configs) — supply chain risk
**✅ RESOLVED — PR #45.** `DEFAULT_PROTECTED_PATHS` extended with `uv.lock`, `go.sum`, `Gemfile.lock`, `Pipfile.lock`, `composer.lock`, and CI surfaces (`.gitlab-ci.yml`, `.circleci/`, `Jenkinsfile`, `azure-pipelines.yml`, `dependabot.yml`). `uv.lock` test case added. Same single `is_protected_path` matcher (C1 invariant) preserved.

**Files:** `src/oxison/engine/engconfig.py:31`, `engine/protected.py`, `engine/gates.py`, `oxipensa_gate.py`, hardening tests.

### 5. Direct `oxison build` (roadmap ingestion) bypasses plan-gate / protected checks
**✅ RESOLVED — PR #49.** `cmd_build` now runs a protected-path check at ingest, reusing the same `is_protected_path` matcher (identical coercion to `ingest_roadmap`), failing early before budget spend. Deliberately scoped to the protected-path **security** check (not the planner's quality/shape gate), so legitimate terse direct-build roadmaps still ingest; grader remains the authoritative backstop.

**Files:** `src/oxison/engine/roadmap_ingest.py`, `cli.py` (`cmd_build`), `oxipensa_gate.py`.

### 6. Layer-2 container incomplete hardening (egress + resources)
**✅ RESOLVED — PR #30 (egress) + PR #54 (resources).** Egress narrowed via in-container srt (#30). `build_run_argv` now applies generous `--memory` (4g) + `--pids-limit` (2048) **ceilings** (cap memory exhaustion + fork bombs without failing to start on smaller hosts). Deliberately **not** `--cpus` — a throttle would slow wall-clock and risk pushing a slow-but-legit worker past the 30-min timeout; CPU soft-DoS is already bounded by the timeout. Overridable via `EngineConfig`; `None` omits.

**Files:** `src/oxison/engine/container.py:85` (build_run_argv), `engine/engconfig.py`, Dockerfile.

### 7. Loose version pins on document parser extras (DoS / parser vulns in main process)
**✅ RESOLVED — PR #43/#46 (pins) + PR #55 (pre-parse size cap).** Parser minimums raised to patched releases (`pypdf>=6.13.3`, `python-pptx>=1.0.2`, `python-docx>=1.2`) in pyproject + sources extra. `_safe_extract` now skips any source file over a 64 MiB ceiling **before** handing it to the in-process parser, blocking the size-correlated DoS (zip bombs, quadratic alloc, xref loops). A parse-*timeout* for small-but-pathological files is noted as a deferred follow-up; the catch-all net remains.

**Files:** `pyproject.toml:24-26`, `sources/pdf.py`/`pptx.py`/`docx.py`, `_safe_extract` in `ingest.py`.

---

## Low / Info

### 8. Worker log files and clones have no size/resource caps
**✅ RESOLVED — PR #52.** `cap_log_size` truncates an oversized worker log to ~8 MiB on every exit path (in `finally`, fail-soft), keeping the **head** (worker plan + early actions) **and the tail** — the latter critical because `extract_cost_from_log` scans from the end for the stream-json `result` event; a head-only cap would zero out cost accounting. Called on both `launch_worker` and `launch_worker_container`. Regression test proves the cost line survives capping.

**Files:** `src/oxison/engine/dispatch.py:270`, `container.py:253`.

### 9. Docker image further hardening (beyond unpinned claude)
**✅ RESOLVED — folded into PR #51.** Pinned install + version-in-metadata addressed alongside F1.

**Files:** `docker/oxfaz-worker/Dockerfile`, `engine/container.py:147`.

### 10. PyYAML still required but unused (bloats attack surface)
**✅ RESOLVED — PR #42.** Removed from base `dependencies` (it was the only base dep; zero `import yaml` anywhere in `src/` — all references are string literals). `uv.lock` regenerated; base deps now `[]`. (Same PR also fixed an unrelated `uv.lock` version drift.)

**Files:** `pyproject.toml:20`.

### 11. STT / other minor argv + off-host notes
**✅ RESOLVED — covered by F2 disposition (PR #48).** `--stt-key` received the same DANGER help + env-var steer as `--api-key`.

### 12. Minor FS/path edges
**ℹ️ Acknowledged.** MacOS container mount restriction, scratch TMPDIR handling, long-path/symlink cases — existing guards (repomap symlink skips, path resolves/exists checks) deemed sufficient under the threat model; no change required.

### Info
- Ruff S ignores (S603/S607) intentional and commented (argv-form subprocess). web.py ignores S310 for documented user-URL fetch.
- All automated scanners (gitleaks, pip-audit, ruff-S on src, mypy) clean.
- Hardening tests + C1/C2 invariants pass.

---

## What Was Good (defense in depth confirmed)
- **Read-only guarantee (C2):** argv-level `--allowedTools Read,Glob,Grep` (no Bash); a prompt-injected worker physically cannot write/exec in target.
- **Subprocess safety:** 100% list-form `create_subprocess_exec`/`subprocess.run([list])`. No `shell=True`.
- **Auth boundaries:** keys never in child argv; narrow env whitelist; provider overlays explicitly constructed.
- **Sandbox L1 (srt):** deny-write `.git/config`+hooks, denyRead `~/.ssh`, per-worker TMPDIR, domain allowlist.
- **L2 container:** single rw mount, `--cap-drop ALL`, no-new-privs, self-contained clone, force rm in finally.
- **Protected + grader + gate (C1):** single `is_protected_path` used by plan-gate AND post-diff grader; `..` treated as protected; segment-anchored.
- **Input validation:** strong SSRF in web.py; safe identifiers in roadmap.
- **Persistence:** all SQLite with `?` params; WAL pragmas; no dynamic SQL.

---

*Original report generated 2026-06-15 by Grok 4.3. Resolution banner + per-finding status added 2026-06-18 after all findings were remediated/dispositioned across PRs #42–#55. The original file (untracked) was lost to a concurrent checkout's working-tree churn and reconstructed from the session record + verified against `main`.*

**End of audit — all findings closed.**
