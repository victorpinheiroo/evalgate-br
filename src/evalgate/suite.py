"""The contract a project implements to be evaluated (adapters live in A and C, not here).

Two shapes:
- PromptSuite: one model call per case (system prompt + input); Inspect calls the model, with
  its provider, cache, concurrency and retries.
- PipelineSuite: the project's own pipeline answers each case with the model under test
  (retrieval, tools, verification...). Evalgate still owns cases, scoring, records and stats.
Scoring is deterministic by default; `Verdict.detail` carries what the scorer saw.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class Case:
    id: str
    input: str
    target: Any
    meta: dict = field(default_factory=dict)
    # A behaviour that must not break even once (asking back, declining): too few cases to reach
    # statistical significance. See docs/adr/0002-critical-cases.md.
    critical: bool = False


@dataclass(frozen=True)
class Verdict:
    correct: bool
    score: float
    answer: str
    detail: dict = field(default_factory=dict)
    # Model time as the project measured it (a pipeline's own cache hides it from the runner).
    latency_ms: int | None = None


def fingerprint(path: Path) -> str:
    """Short content hash of a golden set or prompt file, for `version` and `prompts()`.

    An edit that forgot to bump the declared version still changes the run's identity. Line
    endings are normalized so Windows and Linux checkouts agree.
    """
    return hashlib.sha1(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:8]


class Suite(Protocol):
    name: str
    version: str  # bump when cases or scoring change; part of every run's identity

    def cases(self) -> list[Case]: ...

    def score(self, case: Case, output: Any) -> Verdict: ...


class PromptSuite(Suite, Protocol):
    system: str

    def prompts(self) -> dict[str, str]:  # {prompt name: version}, recorded with the run
        ...


class PipelineSuite(Suite, Protocol):
    fresh: bool  # set by evalgate: when True, `solve` must bypass the project's response cache

    async def solve(self, case: Case, model_id: str) -> Any:
        """Run the project's pipeline for `case` with `model_id`; return what `score` reads.

        Return JSON-serializable data (it goes to the Inspect log). Raise when the provider
        failed (rate limit, outage): the case is recorded as an error and retried on resume,
        instead of counting as a wrong answer.
        """
        ...

    def prompts(self) -> dict[str, str]: ...
