"""Request models → oxison argv.

Each model mirrors a subset of one CLI command's *verified* flag surface (read
from ``cli.py``/``config.py``) and knows how to render itself into the argv the
launcher spawns. Two invariants:

* **No secrets are accepted.** ``--api-key``/``--stt-key`` are deliberately not
  fields — the child inherits the server's auth (host OAuth login + ``oxison
  auth`` keychain), so keys never transit the API.
* **Only the flags that exist.** Every emitted flag was confirmed against the
  argparse definitions; there are no invented options.

Phase 1–4 ship ``run``/``plan``/``ideate`` launching and read-only build
monitoring. The build *launcher* (the money-spending surface) is Phase 5 and is
intentionally not modelled here yet.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    """``oxison run <target> [flags]`` — comprehend a repo + write docs."""

    target: str
    output_dir: str | None = None
    model: str | None = None
    provider: str | None = None
    max_budget_usd: float | None = None
    chunk_threshold: int | None = None
    max_concurrency: int | None = None
    resume: bool = False
    add: list[str] = Field(default_factory=list)
    sources: str | None = None
    ocr: bool = False
    bare: bool = False

    def argv(self) -> list[str]:
        args = ["run", self.target]
        if self.output_dir:
            args += ["--output-dir", self.output_dir]
        if self.model:
            args += ["--model", self.model]
        if self.provider:
            args += ["--provider", self.provider]
        if self.max_budget_usd is not None:
            args += ["--max-budget-usd", str(self.max_budget_usd)]
        if self.chunk_threshold is not None:
            args += ["--chunk-threshold", str(self.chunk_threshold)]
        if self.max_concurrency is not None:
            args += ["--max-concurrency", str(self.max_concurrency)]
        if self.resume:
            args.append("--resume")
        for src in self.add:
            args += ["--add", src]
        if self.sources:
            args += ["--sources", self.sources]
        if self.ocr:
            args.append("--ocr")
        if self.bare:
            args.append("--bare")
        return args


class PlanRequest(BaseModel):
    """``oxison plan <comprehension> [flags]`` — comprehension.json → roadmap."""

    comprehension: str
    output_dir: str | None = None
    repo: str | None = None
    answers_file: str | None = None
    max_tasks: int | None = None
    relevance_min_score: float | None = None
    model: str | None = None
    provider: str | None = None
    max_budget_usd: float | None = None
    bare: bool = False

    def argv(self) -> list[str]:
        args = ["plan", self.comprehension]
        if self.output_dir:
            args += ["--output-dir", self.output_dir]
        if self.repo:
            args += ["--repo", self.repo]
        if self.answers_file:
            args += ["--answers-file", self.answers_file]
        if self.max_tasks is not None:
            args += ["--max-tasks", str(self.max_tasks)]
        if self.relevance_min_score is not None:
            args += ["--relevance-min-score", str(self.relevance_min_score)]
        if self.model:
            args += ["--model", self.model]
        if self.provider:
            args += ["--provider", self.provider]
        if self.max_budget_usd is not None:
            args += ["--max-budget-usd", str(self.max_budget_usd)]
        if self.bare:
            args.append("--bare")
        return args


class IdeateRequest(BaseModel):
    """``oxison ideate [flags]`` — greenfield plan from a brief + sources."""

    brief: str | None = None
    brief_file: str | None = None
    add: list[str] = Field(default_factory=list)
    sources: str | None = None
    url: list[str] = Field(default_factory=list)
    output_dir: str | None = None
    answers_file: str | None = None
    max_tasks: int | None = None
    relevance_min_score: float | None = None
    model: str | None = None
    provider: str | None = None
    max_budget_usd: float | None = None
    bare: bool = False

    def has_input(self) -> bool:
        """ideate needs at least one input — mirror the CLI's own requirement so
        the API rejects an empty request before spawning a doomed subprocess."""
        return bool(self.brief or self.brief_file or self.add or self.sources or self.url)

    def argv(self) -> list[str]:
        args = ["ideate"]
        if self.brief:
            args += ["--brief", self.brief]
        if self.brief_file:
            args += ["--brief-file", self.brief_file]
        for src in self.add:
            args += ["--add", src]
        if self.sources:
            args += ["--sources", self.sources]
        for u in self.url:
            args += ["--url", u]
        if self.output_dir:
            args += ["--output-dir", self.output_dir]
        if self.answers_file:
            args += ["--answers-file", self.answers_file]
        if self.max_tasks is not None:
            args += ["--max-tasks", str(self.max_tasks)]
        if self.relevance_min_score is not None:
            args += ["--relevance-min-score", str(self.relevance_min_score)]
        if self.model:
            args += ["--model", self.model]
        if self.provider:
            args += ["--provider", self.provider]
        if self.max_budget_usd is not None:
            args += ["--max-budget-usd", str(self.max_budget_usd)]
        if self.bare:
            args.append("--bare")
        return args


__all__ = ["IdeateRequest", "PlanRequest", "RunRequest"]
