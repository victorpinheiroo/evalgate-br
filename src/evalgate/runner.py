"""Run a suite against a model through Inspect, record every case in runs.sqlite, resume.

    evalgate run --suite evalgate.suites.ncm:NcmSuite --model databricks/databricks-gpt-oss-20b

The run id is derived from (suite, suite version, model, git sha, prompt versions), so running
the same thing twice resumes the same run instead of starting over: only cases without a
successful row are sent to the model. Uncommitted changes are part of the sha. Rows are written as
each case finishes, so an interrupted run keeps what it had.

Paths are relative to the directory evalgate runs in, i.e. the project being evaluated.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from inspect_ai import Task
from inspect_ai import eval as inspect_eval
from inspect_ai.dataset import Sample
from inspect_ai.scorer import Score, Target, accuracy, scorer, stderr
from inspect_ai.solver import Generate, TaskState, generate, solver, system_message

from evalgate.providers import prepare, spec
from evalgate.store import Store
from evalgate.suite import Case, Suite

DB = Path("runs") / "runs.sqlite"
LOGS = Path("logs")


def load_suite(path: str) -> Suite:
    """'package.module:ClassName' -> instance."""
    mod, _, cls = path.partition(":")
    return getattr(importlib.import_module(mod), cls)()


def git_sha(cwd: Path | None = None) -> str | None:
    """Short HEAD sha; "<sha>-<hash of the changes>" when the working tree is dirty."""

    def git(*args: str) -> bytes:
        return subprocess.run(["git", *args], capture_output=True, cwd=cwd, check=True).stdout

    try:
        sha = git("rev-parse", "--short", "HEAD").decode().strip()
        changes = git("status", "--porcelain")
        if changes:
            sha += "-" + hashlib.sha1(changes + git("diff", "HEAD")).hexdigest()[:6]
        return sha
    except (OSError, subprocess.CalledProcessError):
        return None


def run_id_for(suite: Suite, model_id: str, sha: str | None, prompts: dict) -> str:
    key = json.dumps([suite.name, suite.version, model_id, sha, prompts], sort_keys=True)
    return hashlib.sha1(key.encode()).hexdigest()[:12]


@dataclass
class RunResult:
    run_id: str
    total: int
    ran: int
    correct: int
    errors: int


def _scorer_for(suite: Suite, by_id: dict[str, Case], store: Store, rid: str):
    @scorer(metrics=[accuracy(), stderr()])
    def suite_scorer():
        async def score(state: TaskState, target: Target) -> Score:
            case = by_id[str(state.sample_id)]
            output = state.metadata.get("pipeline_output", state.output.completion)
            v = suite.score(case, output)
            latency = v.latency_ms
            if latency is None and state.output.time is not None:
                latency = int(state.output.time * 1000)
            detail = v.detail | {"critical": case.critical}
            store.record(rid, case.id, v.correct, v.score, v.answer, None, latency, detail)
            return Score(
                value=1.0 if v.correct else 0.0,
                answer=v.answer,
                metadata={"detail": v.detail, "score": v.score},
            )

        return score

    return suite_scorer()


def _pipeline_solver(suite, model_id: str):
    @solver
    def run_pipeline():
        async def solve(state: TaskState, generate: Generate) -> TaskState:
            case = Case(
                id=str(state.sample_id),
                input=state.input_text,
                target=None,
                meta=state.metadata.get("case_meta", {}),
            )
            state.metadata["pipeline_output"] = await suite.solve(case, model_id)
            return state

        return solve

    return run_pipeline()


def run(
    suite: Suite,
    model_id: str,
    label: str | None = None,
    db: Path = DB,
    limit: int | None = None,
    project_dir: Path | None = None,
    only: set[str] | None = None,
    attempt: str | None = None,
) -> RunResult:
    """`attempt` names an independent repetition: its own run, every case asked again, no cache."""
    s = spec(model_id)
    prepare(model_id)
    prompts = suite.prompts()
    sha = git_sha(project_dir)
    rid = run_id_for(suite, model_id, sha, prompts) + (f"-{attempt}" if attempt else "")
    suite.fresh = attempt is not None
    store = Store(db)
    store.ensure_run(rid, f"{suite.name}@{suite.version}", model_id, sha, prompts, label)

    cases = [c for c in suite.cases() if only is None or c.id in only][:limit]
    by_id = {c.id: c for c in cases}
    todo = [c for c in cases if c.id not in store.done_cases(rid)]
    if todo:
        samples = [
            Sample(
                id=c.id,
                input=c.input,
                target=json.dumps(c.target, ensure_ascii=False),
                metadata={"case_meta": c.meta},
            )
            for c in todo
        ]
        is_pipeline = hasattr(suite, "solve")
        solvers = (
            [_pipeline_solver(suite, model_id)]
            if is_pipeline
            else [system_message(suite.system), generate(cache=not suite.fresh)]
        )
        task = Task(
            dataset=samples,
            solver=solvers,
            scorer=_scorer_for(suite, by_id, store, rid),
            name=suite.name,
        )
        logs = inspect_eval(
            task,
            # A pipeline calls the model through the project's own client, not through Inspect.
            model="none/none" if is_pipeline else s.inspect_model,
            log_dir=str(LOGS / suite.name),
            display="none",
            log_level="warning",
            max_connections=s.max_connections,
            max_samples=s.max_connections,
            fail_on_error=False,
            max_retries=s.max_retries,
            temperature=0,
        )
        log = logs[0]
        if log.status != "success" and not log.samples:
            raise RuntimeError(log.error.message if log.error else f"eval {log.status}")
        for sample in log.samples or []:
            if sample.error:  # finished cases were recorded by the scorer
                latency = int((sample.total_time or 0) * 1000)
                error = sample.error.message[:500]
                store.record(rid, str(sample.id), None, None, None, error, latency)
    rows = {k: r for k, r in store.results(rid).items() if k in by_id}
    return RunResult(
        rid,
        len(cases),
        len(todo),
        sum(1 for r in rows.values() if r["correct"] == 1),
        sum(1 for r in rows.values() if r["error"]),
    )
