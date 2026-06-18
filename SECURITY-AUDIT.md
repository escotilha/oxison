# Oxison Security Audit Report

---

> ## ⟢ DISPOSITION (updated 2026-06-18, verified against `main`)
>
> Findings remediated in an autonomous fix loop. Status verified against live code, not assumed from this doc.
>
> | # | Sev | Status | Where |
> | --- | --- | --- | --- |
> | **F2** `--api-key` argv | High | ✅ **Fixed (docs)** — argv-scrub half still open | PR #48 |
> | **F3** `--ocr` import RCE | High | ✅ **Fixed (warning)** — import deliberately unchanged; RCE framing overstated (console-script, not CWD-hijackable) | PR #47 |
> | **F4** protected paths | Med | ✅ **Fixed** (uv.lock/go.sum/CI added) | PR #45 |
> | **F5** direct-build gate | Med | ✅ **Fixed** (protected-path-only scope; host-escape check still enforced via ingest) | PR #49 |
> | **F7** parser pins | Med | ✅ **Fixed (bounds)** — runtime size/timeout caps still open | PR #46 |
> | **F10** PyYAML | Low | ✅ **Already fixed** (dropped from base deps) | PR #42 |
> | **F6** container hardening | Med | ◑ **Partial** — egress narrowed via in-container srt (PR #30); `--memory`/`--cpus`/`--pids-limit` resource limits still **OPEN** | PR #30 |
> | **F1** unpinned claude-code | High | ☐ **OPEN** — Dockerfile still `npm install -g @anthropic-ai/claude-code` (no `@version`) | — |
> | **F2-scrub** sys.argv redaction | — | ☐ **OPEN** | — |
> | **F7-caps** parser timeouts | — | ☐ **OPEN** | — |
> | **F8** log size cap | Low | ☐ **OPEN** — 2 unbounded `open(log_path,"wb")` writers | — |
> | **F9/F11/F12/Info** | Low/Info | ☐ **OPEN** (low-value: Docker digests, STT argv, FS edges) | — |
>
> Also independently remediated earlier (pre-loop): CTO-audit container egress (#30), fence-breakout/cred-deny/SSRF (#32), pypdf DoS (#43).

---

# Oxison Security Audit Report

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
- Cross-check against existing [SECURITY.md](/Users/psm2/code/oxison/SECURITY.md) and [examples/oxison-self/SECURITY-NOTES.md](/Users/psm2/code/oxison/examples/oxison-self/SECURITY-NOTES.md) (the latter is a prior self-generated scan of this tree)
- Threat model alignment (untrusted repo + malicious sources/roadmaps + prompt injection + supply chain)

**Overall Posture:** Strong by design. Core invariants (read-only workers structurally limited at argv level to Read/Glob/Grep; build workers behind worktree + srt/container + grader + guardrails) are mechanically enforced, tested (C1 parity, readonly_invariant, schema pinning), and effective. No hardcoded secrets, no shell injection, parameterized SQL everywhere, safe (list-form) subprocess, good SSRF in web, env whitelisting as secrets boundary. gitleaks/pip-audit/ruff-S clean on real issues.

However, several prior low/med findings from the self-generated SECURITY-NOTES remain unaddressed, plus new High/Med issues around the (externally vulnerable) Claude Code CLI dependency, a dynamic import RCE vector in optional OCR, missing protected lockfiles/CI files, direct-roadmap ingestion bypassing gates, loose pins on document parsers, and incomplete container hardening.

**Summary of Findings (from combined reviews):**  
0 Critical  
3 High  
5 Medium  
5 Low  
2 Info  

All findings include file:line refs, evidence, severity rationale (under the documented threat model), and concrete recommendations.

---

## High Severity

### 1. Unpinned + known-vulnerable Claude Code CLI dependency (supply chain / RCE risk via binary)
**Files:** `docker/oxfaz-worker/Dockerfile:20`, `src/oxison/engine/container.py:85` (build_run_argv), `src/oxison/dispatch.py` (build_argv), preflight checks, README install docs, engine/sandbox preflight.

**Evidence:** 
- Dockerfile: `RUN npm install -g @anthropic-ai/claude-code && claude --version` (no `@x.y.z` or digest).
- Host path (srt or bare `claude`): discovered via `shutil.which` + version string only; no pin, hash, or signature verification.
- The `claude -p` binary (with `--allowedTools` or FULL_WRITE + bypassPermissions) is the *only* execution surface for both read-only comprehension and write build workers. Malicious repo content (read by Glob/Read) or crafted context can interact with the binary.

Public research (2026) disclosed multiple critical issues in Claude Code:
- Command injection / RCE via project config/hooks/MCP/env (e.g. CVE-2025-59536, CVE-2026-21852, CVE-2026-24887 and related), allowing bypass of confirmations, arbitrary commands, and API key exfil simply by opening/processing an untrusted repo. 
- Affected areas include command-lookup (TERMINAL), editor paths, auth helpers, .claude/settings.json hooks, and project-load flows. Some fixed in 2.0.x/2.1.x but new reports continue; the attack surface includes files the oxison workers deliberately read.

Even with oxison's `--allowedTools Read,Glob,Grep` (or sandbox), the binary itself parsing repo files / receiving tool results / using env can be exploited before oxison-level controls apply. Preflight only does `--version`. Sandbox/container contains *after* the binary runs.

**Severity:** High — direct conflict with "untrusted repo" threat model; read-only guarantee is at the *tool set* layer, not the binary layer. A vuln in claude affects every oxison user.

**Recs:**
- Pin explicit version in Dockerfile (e.g. `@anthropic-ai/claude-code@2.1.178`) + document exact pinned version + update process in MANUAL.md / CHANGELOG.
- In `resolve_srt_binary` / preflight / container launch: after discovery, verify version against an allowlist or known-good (or at minimum log the exact version).
- Consider post-install verification (npm hash or `claude --version` + known string).
- Add env sanitization wrapper for known risky vars (TERMINAL, EDITOR, etc.) before invoking claude, even inside sandbox.
- Monitor Anthropic advisories / GitHub security for claude-code; treat as high-risk dep. Re-pin deliberately on verified safe releases.
- For read-only workers: the `--no-session-persistence` + tool limit helps, but still surface the binary risk in SECURITY.md.

### 2. `--api-key` (and `--stt-key`) exposed in parent process argv
**Files:** `src/oxison/cli.py:72` (and duplicate add_argument across subparsers for run/plan/ideate/build), `72`, `116` (stt), `build_run_config` etc., `src/oxison/config.py:112` (resolve), `dispatch.py:256` (build_env only puts in *child* env).

**Evidence:** `argparse` stores raw `--api-key sk-ant-...` (and stt equivalent) in `sys.argv` for the lifetime of the oxison parent process. Visible to `ps aux`, shell history, CI logs, other users on shared host, core dumps. Child workers receive via `env` (ANTHROPIC_API_KEY or -e NAME for container) — correct for children, but parent exposure remains. Prior SECURITY-NOTES #5 called this "Low" and recommended env-var preference + docs.

Same for STT key (passed through to RecordingAdapter even if stubbed).

**Severity:** High in context of #1 (claude vulns) + shared/CI hosts. A local observer gets the key that then flows to workers (and potentially exfiltrated if claude bug triggers).

**Recs:**
- Update CLI help, MANUAL.md, SECURITY.md, and examples to **strongly prefer** `OXISON_API_KEY` / `ANTHROPIC_API_KEY` (and equiv for --stt-key) over `--api-key`. Make the flag "DANGER: visible in argv/ps".
- Consider deprecating `--api-key` or reading it via fd / keyring / stdin in future.
- After parse, consider scrubbing `sys.argv` (replace key with redacted) for any downstream logging.
- In build preflight/container: already requires bare for container (good); extend warnings.

### 3. Unsafe dynamic import / RCE via optional OCR adapter (`--ocr`)
**Files:** `src/oxison/sources/ocr.py:38` (`_load_ocr_service`: `from src.document_extraction import get_ocr_service`), `43` (extract), `ingest.py:67` (OcrAdapter), `pipeline.py:59`, `cli.py` (the --ocr flag), `sources/base.py` (_safe_extract catch-all).

**Evidence:** Lazy import of `src.document_extraction` (note the "src." prefix, described as "optional, unpublished `document_extraction` package" in docs). Import happens in `available()` (called early) and `extract()` on any `--ocr` PDF/image. Python import finds via sys.path[0] (cwd or script dir) first, then PYTHONPATH. An attacker-controlled dir (target repo root, extra --sources dir, or CWD when oxison invoked) containing `src/document_extraction.py` (or package) will be imported into the *main oxison process* (unsandboxed, full user privileges) and `service.process_document(user_pdf_bytes)` executes attacker code.

This runs during deterministic ingest, *before* any AI worker, sandbox, or budget spend. The package is never an oxison dep (good), but the import name + "src." makes hijack trivial. Only tests monkeypatch it; no allowlist or absolute-path guard. Falls back to skip only on ImportError after the bad import succeeded.

**Severity:** High — RCE in the oxison host process from a user-supplied file + flag. Violates "all adapters are read-only and local" assumption for this opt-in path.

**Recs:**
- Change the import to a top-level conventional name (e.g. `import document_extraction`) and document exact pip name / install instructions.
- Or: use importlib with explicit path / allowlist of safe locations (never relative to CWD/target).
- In `available()` / preflight for --ocr: loudly warn " --ocr executes third-party code with your full privileges; only use packages you trust".
- Wrap the import + call in a restricted subprocess or at minimum add size caps + timeout around `process_document`.
- Consider promoting to a proper optional extra with entry point rather than magic import.
- If the "src." is intentional for some dev setup, add a comment + guard.

---

## Medium Severity

### 4. Incomplete protected paths (missing lockfiles + CI configs) — supply chain risk
**Files:** `src/oxison/engine/engconfig.py:31` (DEFAULT_PROTECTED_PATHS), `engine/protected.py` (is_protected_path matcher), `engine/gates.py:46`, `oxipensa_gate.py:116`, `test_platform_hardening.py`, tests for gates.

**Evidence:** List has package-lock.json, pnpm/yarn, poetry, Cargo. Missing (as called out in prior SECURITY-NOTES #2, still present):
- `uv.lock` (oxison itself uses uv + this lockfile is in tree)
- `go.sum`, `Gemfile.lock`, `Pipfile.lock`, `composer.lock`
- Broader CI: `.gitlab-ci.yml`, `.circleci/`, `Jenkinsfile`, `azure-pipelines.yml`, `.github/dependabot.yml`, etc.

A worker (prompt-injected via untrusted roadmap or repo) can modify an unprotected lockfile; grader (post `git diff`) and plan-gate only consult the list. No change to matcher needed — just extend the tuple.

**Severity:** Medium (supply chain via tampered deps in the built artifact). Prior note already flagged.

**Recs:** Add the missing ones to DEFAULT_PROTECTED_PATHS (segment-anchored rules work for them). Add `uv.lock` test case. Expand for common CI surfaces. Update the hardening test.

### 5. Direct `oxison build` (roadmap ingestion) bypasses plan-gate / protected checks
**Files:** `src/oxison/engine/roadmap_ingest.py` (load_roadmap + ingest_roadmap: only schema + is_safe_identifier + shape), `cli.py:568` (cmd_build: load + ingest then dispatch), contrast `oxipensa_gate.py` + `oxipensa.py` (full gate before writing roadmap.json).

**Evidence:** When user points `oxison build` at a pre-existing (or hand-crafted/tampered) `roadmap.json`, only basic validation occurs. `files_hint` with protected paths, missing acceptance, huge task counts, cycles, etc. are accepted into TaskStore. Workers dispatched (budget spent) before the post-execution `grade_diff` catches protected hits. The C1 invariant (same protected rejection by gate + grader) is only for the Oxipensa-generated path.

**Severity:** Medium — bypass of the "planner self-corrects or never writes bad plan" guarantee for the direct-build UX.

**Recs:** At ingest time (or before first dispatch/lock claim), run the relevant subset of `gate_roadmap` (esp. protected_path checks on files_hint, acceptance presence, basic shape). Fail or mark offending tasks early with clear reason. Keep grader as backstop.

### 6. Layer-2 container incomplete hardening (egress + resources)
**Files:** `src/oxison/engine/container.py:85` (build_run_argv comment: "--network left at rootless default"), `launch_worker_container`, `engine/engconfig.py` (sandbox_layer), Dockerfile.

**Evidence:** Only bind-mount is workspace (strong FS win vs L1). But: no `--network` restriction (worker can reach arbitrary internet; contrast srt's DEFAULT_SANDBOX_DOMAINS + provider append), no `--memory`/`--cpus`/`--pids-limit`, no `--read-only` + tmpfs for scratch. A compromised build worker (Bash + full tools inside) can exfil or DoS. MacOS $HOME restriction is a partial guard but not security.

Matches prior note #1 (still open) + subagent expansion.

**Severity:** Medium (FS isolation excellent; network/resource weaker than L1).

**Recs:** Implement the "egress narrowing follow-up" with custom network / slirp rules matching srt domains. Add resource limits in build_run_argv. Consider read-only root + explicit tmpfs. Update design spec + preflight.

### 7. Loose version pins on document parser extras (DoS / parser vulns in main process)
**Files:** `pyproject.toml:24` (pypdf>=4), `25` (python-pptx>=0.6), `26` (python-docx), sources/pdf.py / pptx.py / docx.py + ocr, `_safe_extract` in ingest.py, the sources extra.

**Evidence:** Ingest of user `--add` / `--sources` PDFs etc. happens in main process with loose lower bounds. Parsers have history of DoS (zip bombs, xref loops, huge allocations) and specific recent CVEs reported in 2026 era for pypdf etc. `_safe_extract` only catches exceptions (graceful skip), no pre-emptive size/time caps on the parse step itself. Opt-in but "commonly used" per docs.

**Severity:** Medium — local DoS/hang on malicious user file before AI stage.

**Recs:** Bump minimums in all three places (pyproject + optional + sources) to post-vuln versions. Add bounded readers or timeouts around adapter.extract calls. Document risk of untrusted documents.

---

## Low / Info

### 8. Worker log files and clones have no size/resource caps (log + prior #6)
**Files:** `src/oxison/engine/dispatch.py:270` (`with open(log_path, "wb")`), `container.py:253`, various scratch/clone paths.

A verbose or looping worker can fill `oxison-build/logs/` or disk before the wall-clock timeout kills it. (Phase-1 read-only caps stream at 1MB in memory.)

**Rec:** Add a size ceiling to the log writer (truncate + marker after N MB) or use a limited stream wrapper. Document.

### 9. Docker image further hardening (beyond unpinned claude)
**Files:** `docker/oxfaz-worker/Dockerfile`, `engine/container.py:147` (build_image).

Root install of claude then switch user; no digest pins on base; no HEALTHCHECK; apt minimal but improvable; no seccomp at runtime specified.

**Recs:** Pin node + claude with digests/SHAS. chown after global install or install as worker. Add labels / hardened FROM if possible. Record exact claude version in image tags or build metadata.

### 10. PyYAML still required but unused (bloats attack surface) — prior #4
**Files:** `pyproject.toml:20` (`dependencies = ["PyYAML>=6.0"]`), zero `import yaml` or equivalent in src/ (confirmed by repeated greps).

**Rec:** Remove from base deps (or move to optional extra if future safe_load needed). pip-audit clean on 6.0.3 but historical RCE family makes carrying it pointless.

### 11. STT / other minor argv + off-host notes
--stt-key has same argv exposure. Recording path (when implemented) uploads user files off-host (documented opt-in).

**Rec:** Same treatment as api-key. Ensure key never appears in logs or worker prompt.

### 12. Minor FS/path edges
MacOS container mount restriction, scratch TMPDIR handling, long-path/symlink cases (repomap already skips some symlinks).

**Rec:** Early hard errors + docs. Add more tests.

### Info
- Ruff S ignores (S603/S607) are intentional and commented (argv-form subprocess, "git"/"claude" in PATH). Tests ignore more for fakes. web.py ignores S310 for documented user-URL fetch.
- All automated scanners (gitleaks, pip-audit, ruff-S on src, mypy) clean for new issues.
- Hardening tests + C1/C2 invariants pass.
- No other classes of classic vulns found (SQLi, shelli, unsafe deserial, eval, hardcoded creds, etc.).

---

## What Was Good (defense in depth confirmed)
- **Read-only guarantee (C2):** argv-level --allowedTools Read,Glob,Grep (no Bash) in `config.py:34`, `dispatch.py:144` (build_argv), `engine/invoke.py:74` (ToolSet.READ_ONLY). A prompt-injected worker physically cannot write/exec in target. Verified in tests + skill post-run git checks.
- **Subprocess safety:** 100% list-form `create_subprocess_exec` / `subprocess.run([list])`. No shell=True, no string commands. Prompt always last positional after flags.
- **Auth boundaries:** Keys never in child argv; env whitelist narrow + documented (`_BASE_ENV_WHITELIST`); provider overlays explicitly constructed (never ambient ANTHROPIC_* leak); separate for bare vs OAuth.
- **Sandbox L1 (srt):** deny-write carveouts for .git/config + hooks, denyRead for ~/.ssh etc., per-worker TMPDIR, domain allowlist. Settings built deterministically and tested.
- **L2 container:** single rw mount, --cap-drop ALL, no-new-privs, self-contained clone for git, force rm in finally. Bare auth enforced.
- **Protected + grader + gate (C1):** single `is_protected_path` in `protected.py` used by both plan-gate and post-diff grader. .. treated as protected. Casefold. Segment-anchored (no naive prefix bypasses). Hardening test asserts parity.
- **Input validation:** web.py strong SSRF (scheme + getaddrinfo + ipaddress block private/loopback + redirect re-validation + size/timeout). Path resolves + exists checks. Safe identifiers in roadmap.
- **Persistence:** All SQLite with ? params (taskstore + memory/store). WAL + pragmas for concurrency. No dynamic SQL.
- **Error / resource:** Timeouts + pg kill escalation everywhere. 1MB stream cap for read-only. Budget floors/ceilings (LP1-3).
- **Ingest safety:** Local-only except explicit opt-in STT + user URLs (both capped). Adapters degrade gracefully. No writes back to inputs.
- **Tests:** Cross-stage seams, schema rejection, protected parity, argv construction, sandbox settings, container argv/env hygiene all exercised.
- **Scanners clean + no secrets in tree/git history.**

The design philosophy ("oxison owns every write", "structurally read-only", "grader as backstop") is consistently applied.

---

## Comparison to Prior SECURITY-NOTES.md (examples/oxison-self/)
The 6 findings from the prior self-scan are **still present and valid** (no material changes):
1. Container unrestricted egress — Medium (now expanded w/ resource limits in this audit).
2. Missing lockfiles in DEFAULT_PROTECTED_PATHS — Medium (uv.lock still absent; oxison uses it).
3. Docker claude-code unpinned — Low (now High when combined with disclosed claude CVEs).
4. Unused PyYAML — Low (still in base deps).
5. --api-key argv exposure — Low (now High due to parent + claude vulns).
6. No log file size cap — Low (unchanged).

This audit adds 1 new High (ocr import RCE), 1 new High (claude binary risk formalized), plus Meds around direct-roadmap bypass, parser pins, container resources.

---

## Recommended Next Steps
1. Prioritize the 3 Highs (claude pin + verification, api-key argv mitigation, ocr import guard) — these are the most actionable immediate wins.
2. Add the missing protected paths + test for uv.lock (quick).
3. Gate direct roadmaps at ingest (or at least protected check).
4. Tighten container + bump parser pins.
5. Update SECURITY.md / MANUAL.md / README with the argv preference, ocr warning, and claude pinning guidance.
6. Consider adding a `bandit` or `semgrep` job + trivy on the docker image in CI (CONTRIBUTING mentions security scanning).
7. For the claude dependency: treat as first-class; perhaps vendor a verified launcher or add a "claude verify" preflight subcommand.
8. Re-generate / update examples/oxison-self/SECURITY-NOTES.md after fixes (or add a ROADMAP.md so future runs produce ROADMAP-ANALYSIS instead).

**This audit is a snapshot.** Re-run after any changes to claude usage, ingest adapters, or sandbox. The project already has excellent self-auditing (the SECURITY-NOTES generator) and hardening tests — extend them with the new cases (e.g. ocr import isolation, direct-roadmap gate).

---

*Report generated 2026-06-15. Sources for claude vulns cross-referenced via public disclosures (Check Point, SentinelOne, etc.). No user data or external repos were accessed beyond the local tree and public web for vuln context.*

**End of audit.** All scanners passed; design strong; fix the listed gaps for even tighter posture.

---

# Follow-up Re-Review: 2026-06-18 (3 days later)

**Auditor:** Grok 4.3 (manual + automated re-scan of current tree at v0.5.0)  
**Scope delta:** Same full tree + new post-15th commits (memory wiring, relevance gates, security fence/cred-deny/SSRF fixes, PyYAML drop, pypdf patch, container wiring).  
**Methodology delta:** Fresh ruff --select S + full, pip-audit (uv export), gitleaks (tree + 38 commits), full pytest (504 pass + 77 hardening), targeted re-read of all prior High/Med paths + new memory/* + recent diffs, CVE cross-check on claude-code (Apr 2026 disclosures).  
**No dynamic/fuzzing** (consistent with prior).

## Current Posture (snapshot)
- **Overall:** Still strong by design. The structural invariants (C2 read-only argv chokepoint, C1 protected parity, sandbox L1/L2 fs+egress, grader backstop, narrow env whitelist, parameterized everything, fence + data-not-instructions, grader-only memory capture) remain intact and were exercised by tests. Scanners clean on real issues (ruff S only flags the  documented-intentional subprocess cases; gitleaks 0 leaks across history; pip-audit 0 vulns on runtime deps; 504/504 tests pass).
- **Improvements landed since 2026-06-15 audit:**
  - PyYAML fully removed from base dependencies (was Low #10 / prior #4). `dependencies = []`; no yaml anywhere in src.
  - pypdf bumped (6.13.2→6.13.3) for GHSA-jm82-fx9c-mx94 (partial mitigation on parser surface).
  - Prompt fence breakout closed: `engine/dispatch.py:_fence_safe()` (and memory/inject.py mirror) neutralizes `<task_data>` / `</task_data>` in *every* interpolated untrusted field (title/rationale/acceptance/hints/memory/repo_name) before the Rules section. Explicit HIGH-1 from re-audit.
  - Cred exfil surface reduced: `.config/oxison` added to `DEFAULT_CRED_DENY` in sandbox.py (oxison's own saved keys now denied-read even under srt).
  - SSRF hardening: web.py `_host_is_blocked` now re-evaluates IPv4-mapped IPv6 (`::ffff:127.0.0.1`) as the embedded IPv4 (CAND-2).
  - Redact robustness: `redact_secrets` now called in `finally` in both L1 dispatch and L2 container (covers exceptions/timeouts).
  - Lock-table resource/DoS: `locks_expire` moved inside per-tick cache; batch `executemany` delete (M3).
  - New memory subsystem (feat #37 etc.): lives under protected `oxison-build/memory.db`; capture only on grader-verified + merged outcomes; top_n=5 / max_bank=500 / abstain_min_score=0.25 / full fence neutralization on inject; no pickle (json only); parameterized SQL; optional vecs. Strong hygiene + abstention (better to inject nothing than wrong memory).
  - Relevance gate at plan + ingest boundaries (curbs over-scope roadmaps).
  - Other: container memory_block wiring + macOS egress warning documented in README.
- **External confirmation of claude risk:** Apr 2026 public CVEs (CVE-2026-35020/35021/35022 + related) detail exactly the class flagged in the original audit: OS command injection / RCE via TERMINAL env, editor paths, auth helpers (apiKeyHelper etc. using shell=true), project config/hooks, file-path handling — enabling arbitrary cmd exec and cred exfil (including MEMORY.md history) simply by the binary processing an untrusted tree or env. Validated on versions around 2.1.x. This *directly* amplifies the "untrusted repo" threat model for every oxison invocation.

## Verified Status of Prior Findings (re-checked on live code)
**High (all 3 still present, one partially evidenced by new CVEs):**
1. **Claude Code CLI unpinned + RCE surface (supply chain / binary-layer bypass)** — **High (unchanged, now higher confidence)**  
   `docker/oxfaz-worker/Dockerfile:24`: `npm install -g @anthropic-ai/claude-code @anthropic-ai/sandbox-runtime && claude --version` (no @ver, no digest).  
   Host path: `shutil.which` + preflight only `--version` string (`preflight.py:36`, `cli.py:498`, `container.py:841`). No allowlist, no hash, no post-install verify.  
   Workers (read-only or FULL_WRITE+bypass) invoke the binary against untrusted content; the binary itself auto-loads .claude/*, hooks, project files, env (even with oxison's whitelist + srt/container). The Apr 2026 CVEs confirm file/env/config paths the oxison workers deliberately surface are live exploitation vectors for command injection + key exfil. Sandbox contains *after* the fact in many cases; OAuth host creds are in scope for the claude process.  
   **Evidence lines (current):** Dockerfile:24, engine/container.py:85 (build_run_argv comment + launch), dispatch.py:297 (create_subprocess_exec), preflight.py:63, config.py:34 (READ_ONLY_TOOLS comment), sandbox.py:4.  
   **Recs (reiterated + strengthened):** Pin explicit version + digest in Dockerfile (and document in MANUAL/CHANGELOG the exact pinned rev + update policy). After which, add `claude --version` allowlist or substring check in resolve/preflight/container. Explicitly unset/override risky envs (TERMINAL, EDITOR, VISUAL, etc.) in build_env / pre-spawn for *all* workers. Treat claude-code as first-class high-risk dep (monitor GHSA + Anthropic advisories; consider a thin verified launcher wrapper). Document the residual binary risk in SECURITY.md even for read-only mode. For L1 srt: the settings help but cannot protect against exploits that run before srt fully applies or that abuse the allowed egress.

2. **`--api-key` / `--stt-key` visible in parent argv for process lifetime** — **High (unchanged)**  
   `cli.py:82,174,242,295` (and identical in run/plan/ideate/build subparsers): `add_argument("--api-key"...)`. `argparse` + `sys.argv` retain the literal `sk-ant-...` (and stt) for the entire `oxison` parent. `_resolve_provider_key` and `build_run_config` consume a *copy*, but the Namespace and original argv are untouched (no scrub). Visible via `ps`, shell history, CI logs, core dumps, other users on multi-tenant host. Child workers correctly receive via env only (or `-e NAME` for container).  
   **Evidence:** cli.py:379 (`explicit = getattr(args, "api_key")`), 482 (pass-through), config.py:112 (resolve prefers explicit), 191 (for non-provider), dispatch.py:262 (build_env puts in child only), main:963.  
   **Recs (same):** Strongly prefer/document `OXISON_API_KEY`/`ANTHROPIC_API_KEY` (and equiv) over the flag in all help text, README, MANUAL, SECURITY.md, examples, and the oxison skill. Mark the flag "DANGER: remains visible in ps/argv for parent lifetime". Consider deprecation path or fd/secret-service read in future. Post-parse, `sys.argv` redaction (replace value with `[REDACTED]`) for any logging downstream. Same treatment for --stt-key.

3. **Unsafe dynamic import RCE via `--ocr` (optional OCR adapter)** — **High (unchanged)**  
   `src/oxison/sources/ocr.py:38`: `from src.document_extraction import get_ocr_service` (lazy in `available()` and `extract()`). The name uses "src." prefix; Python import searches sys.path[0] (CWD/script dir) first. Any `--ocr` run over a PDF/image from `--add`/`--sources` (or target tree) will import attacker-controlled `src/document_extraction.py` (or package) **into the main oxison process** (full privileges, pre-sandbox, pre-AI, before any budget). Falls back to skip only after the bad import. Never declared dep; tests only monkeypatch.  
   **Evidence (current, identical):** ocr.py:31 (`_load_ocr_service`), 43, 60 (`process_document`), ingest.py:67 (OcrAdapter), cli.py:122 (`--ocr` flag), pipeline.py:59, sources/base.py: (the _safe_extract net).  
   **Recs (same):** Change import to conventional top-level (`import document_extraction` or `from document_extraction...`) + document the exact optional pip name. Or: `importlib.util` with explicit safe paths (never CWD/target). Loud preflight warning when --ocr: "executes third-party code with your full privileges". Wrap the load+call in a restricted subprocess (timeout/size caps). Promote to proper optional extra with entry point. Add to SECURITY.md.

**Medium (4 still open; 5/6/7 unchanged or only partially improved):**
4. **Incomplete DEFAULT_PROTECTED_PATHS (missing lockfiles + CI)** — **Medium (unchanged)**  
   `engconfig.py:31`: list has package-lock, pnpm/yarn, poetry, Cargo. Still absent: `uv.lock` (oxison itself + uv users), go.sum, Gemfile.lock, Pipfile.lock, composer.lock, plus `.gitlab-ci.yml`, `.circleci/`, `Jenkinsfile`, `azure-pipelines.yml`, `.github/dependabot.yml` etc. A prompt-injected (or hand-crafted direct-build) worker can modify an unprotected lock/CI file; grader only consults the list.  
   **Evidence:** engconfig.py:41-46, protected.py:71 (is_protected_path), gates.py, oxipensa_gate.py:116, test_platform_hardening.py + test_oxipensa_gate.py (tests only use current list entries).  
   **Rec:** Add the missing names (segment-anchored rules work as-is). Add uv.lock test case. Expand CI surfaces. Quick win.

5. **Direct `oxison build` roadmap ingestion bypasses gates** — **Medium (unchanged)**  
   `cli.py:743` (cmd_build): `load_roadmap` + `ingest_roadmap(store, roadmap)` then dispatch. `roadmap_ingest.py:83`: only schema major, is_safe_identifier (path/container safety), basic presence of title/identifier, int priority. `files_hint` (protected paths), acceptance presence, task count caps, cycles etc. are *not* checked here. Oxipensa's `gate_roadmap` (with full protected + plan_file_count_cap etc.) is only for the planner path. Grader runs *after* budget is spent and diff is produced. C1 invariant only for planner-generated roadmaps.  
   **Evidence:** roadmap_ingest.py:70 (load), 103 (safe id only), 115 (files_touched seeded raw), cli.py:775 (ingest), 888 (grader only on outcome). Contrast oxipensa_gate.py + oxipensa.py:219.  
   **Rec:** At ingest (or first lock-claim), run the relevant subset of gate checks (protected on files_hint via is_protected_path, acceptance non-empty, basic cardinality). Fail early with reason. Keep grader as backstop.

6. **L2 container incomplete hardening (resources + egress on macOS)** — **Medium (partially improved)**  
   `container.py:290` (build_run_argv): only `--rm --cap-drop ALL --security-opt no-new-privileges -v ...:rw -w -e ...`. No `--memory`, `--cpus`, `--pids-limit`, `--read-only` + tmpfs, no explicit `--network` (still "left at rootless default" in spirit; Linux path now wraps inner with srt for domain allowlist via bubblewrap inside the image — see Dockerfile:14 + container:273 (srt inside on non-mac)). On Darwin: explicit WARNING (podman VM can't nest srt bind) + egress stays at podman default. Resource DoS/exfil still possible for a fully compromised Bash+write worker.  
   **Evidence:** container.py:114 (`build_run_argv`), 265 (mac warning), 274 (domains only on !Darwin), Dockerfile:24 (npm), 290 (podman run argv), engconfig.py:118.  
   **Rec:** Add resource limits to build_run_argv (and pass from EngineConfig). On Linux implement explicit network narrowing if srt-inside isn't sufficient. Document macOS limitation clearly (already improved in README). Consider read-only root + explicit tmpfs for scratch.

7. **Loose pins + no runtime caps on document parsers (main-process DoS)** — **Medium (one external patch, declared bounds and runtime unchanged)**  
   `pyproject.toml:24-26,28`: pypdf>=4, python-pptx>=0.6, python-docx>=1.1 (sources extra mirrors). Ingest of `--add`/`--sources` (and --ocr) PDFs etc. happens in main process via `_safe_extract` (only catches exceptions; pdf.py/pptx.py/docx.py do direct parse). History of zip-bombs, quadratic alloc, xref loops in these libs; recent CVEs exist. No pre-emptive size/read limit or timeout around the parse step itself (unlike web.py 5MB cap).  
   **Evidence:** pyproject (declared), sources/ingest.py:85 (`_safe_extract`), 120 (ocr), pdf.py: (pypdf.PdfReader etc.), same for pptx/docx.  
   **Rec:** Raise the minimums in *all three* places (pyproject + optionals + sources) to post-2026 patched releases. Add bounded file readers or `signal`/`thread` timeout wrappers around adapter.extract for local files. Loud docs warning for untrusted documents. (The pypdf patch is welcome but insufficient alone.)

**Low / Info (mostly unchanged; one fixed):**
- Log size: still unbounded `open(..., "wb")` in dispatch.py:296 and container.py:304. (Phase-1 read-only caps at 1MB in memory only.) Low.
- Docker image: rootless user good; still no base digest, no claude pin (High), no HEALTHCHECK, apt minimal but could be smaller. Low.
- Stray hygiene: `./~` untracked dir (empty .claude/plans subdir) still present at oxison root (from prior tooling runs). Not git-tracked, no secrets inside, but pollutes the tree. Add '~' / '*/~' to .gitignore or remove. Low.
- --stt-key argv exposure (same as #2).
- Minor FS: macOS $HOME mount requirement (hard error), long paths/symlinks (repomap skips symlinks), scratch TMPDIR per-worker (good).
- Info: All intentional ignores (S603/S607 for argv "git"/"claude"/"security", S310 for web.py user URLs, test fakes) are still documented in pyproject.toml ruff config. gitleaks/pip-audit/ruff-S/mypy/tests all clean for *new* issues. No SQLi, shelli, eval, pickle, unsafe yaml, hardcoded creds, ambient key leaks, or writes outside owned output/worktrees. Memory addition did not introduce any of the above.

## New / Amplified Observations
- The claude binary is now the single largest remaining attack surface (amplified by fresh CVEs that match the exact vectors oxison surfaces: repo files, env, project config). Even perfect oxison controls cannot fully insulate against a vuln inside the thing being invoked.
- Memory is a net positive for safety (abstention + grader gate + caps + fencing + location under protected dir) — no new injection or poisoning path beyond what the fence + grader already handle.
- Relevance gate is a scope-control win (reduces blast radius of bad plans).
- The "structurally read-only" + "grader as backstop" + "sandbox contains the write tier" philosophy continues to hold after new features.
- Future risk (not in tree): the 2026-06-18 web-frontend plan (FastAPI + Vite/React `oxison serve`) will introduce a new network surface, output serving, possibly local auth or upload paths. Will require dedicated review (path traversal on /artifacts, SSRF if proxying, size DoS on uploads, etc.). The plan doc itself calls out "without compromising ... zero-dependency core and ... safety model" as non-negotiable — good.

## Recommended Immediate Next Steps (updated)
1. **Highs first (unchanged priority):** claude pin+verify + risky-env sanitization; deprecate/flag --api-key + argv scrub + docs; guard or warn hard on --ocr dynamic import.
2. Add missing protected paths (uv.lock first) + test cases.
3. Gate direct-build roadmaps at ingest time (protected + basic shape).
4. Resource limits + (where possible) network narrowing for container argv; bump parser lower-bounds + add parse timeouts/caps.
5. Update SECURITY.md / README / MANUAL / skill with: env-var preference (with DANGER note), ocr privilege warning, claude dep risk + pinning policy, macOS container egress limitation.
6. Clean the stray `./~` (rm -rf '~' in the checkout) and consider .gitignore entry or root cause (unexpanded ~ in some path logic).
7. Add CI: trivy on the worker image, perhaps a "claude-verify" preflight subcommand or pinned launcher.
8. Re-run the self-scan generator (`oxison run` on the oxison tree itself, or the SECURITY-NOTES generator) after the above and refresh examples/oxison-self/SECURITY-NOTES.md + ROADMAP if present.
9. For the memory addition: add a dedicated test asserting "no memory injection for ungraded outcomes" and "fence delimiters neutralized in injected block".

**This is a living snapshot.** Re-audit after claude usage changes, any new ingestion adapter, sandbox tweaks, or the web frontend landing. The project has excellent built-in self-auditing (hardening tests, C1/C2 invariants, SECURITY-NOTES generator) — extend the test matrix with the open cases (direct-roadmap protected check, ocr isolation, log size cap, parser bounds).

*Follow-up generated 2026-06-18. Scanners re-run on current tree (gitleaks clean on 38 commits; ruff S only on intentional subprocess; pip-audit clean; 504 tests green). Public claude CVEs from April 2026 consulted via web search for context on the binary risk.*

**End of follow-up.** Design remains disciplined; the three Highs + the four Mediums are the concrete remaining gaps. Fix them and oxison's posture will be even tighter against its documented threat model (untrusted repo + malicious sources/roadmaps + prompt injection + supply chain).