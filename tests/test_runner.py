"""Runner, store and resume, offline with Inspect's mockllm model."""

import subprocess

from evalgate.runner import git_sha, run, run_id_for
from evalgate.store import Store
from evalgate.suite import Case, Verdict, fingerprint
from evalgate.suites.ncm import NcmSuite


def test_mock_run_records_every_case_and_resumes(tmp_path):
    db = tmp_path / "runs.sqlite"
    s = NcmSuite()
    first = run(s, "mockllm/model", db=db, limit=5)
    assert (first.total, first.ran, first.errors) == (5, 5, 0)
    assert first.correct == 0  # mockllm answers a fixed sentence, never an NCM
    rows = Store(db).results(first.run_id)
    assert set(rows) == {"n01", "n02", "n03", "n04", "n05"}
    assert all(r["correct"] == 0 and r["error"] is None for r in rows.values())

    again = run(s, "mockllm/model", db=db, limit=5)
    assert again.run_id == first.run_id and again.ran == 0  # resumed: nothing re-sent


def test_run_identity_changes_with_what_was_evaluated():
    s = NcmSuite()
    base = run_id_for(s, "databricks/x", "abc123", {"p": "1"})
    assert base == run_id_for(s, "databricks/x", "abc123", {"p": "1"})
    assert base != run_id_for(s, "databricks/y", "abc123", {"p": "1"})
    assert base != run_id_for(s, "databricks/x", "def456", {"p": "1"})
    assert base != run_id_for(s, "databricks/x", "abc123", {"p": "2"})


def test_scorer_normalizes_formats():
    s = NcmSuite()
    case = s.cases()[0]  # target 61091000
    assert s.score(case, "6109.10.00").correct
    assert s.score(case, "O NCM é 6109 10 00.").correct
    assert not s.score(case, "61091001").correct
    assert not s.score(case, "").correct


class EchoPipeline:
    """A project pipeline: answers a1 right, a2 wrong; the provider fails on a3 while `down`."""

    name, version = "echo", "1"

    def __init__(self):
        self.down, self.calls = True, []

    def prompts(self):
        return {}

    def cases(self):
        return [Case("a1", "x", "x"), Case("a2", "y", "z"), Case("a3", "w", "w", {"k": 1})]

    async def solve(self, case, model_id):
        self.calls.append((case.id, model_id, case.meta))
        if case.id == "a3" and self.down:
            raise RuntimeError("429 from provider")
        return {"text": case.input}

    def score(self, case, output):
        ok = output["text"] == case.target
        return Verdict(ok, float(ok), output["text"], {"d": 1}, latency_ms=7)


def test_pipeline_suite_errors_are_not_wrong_answers_and_are_retried(tmp_path):
    db, s = tmp_path / "runs.sqlite", EchoPipeline()
    first = run(s, "mockllm/model", db=db, project_dir=tmp_path)
    assert (first.total, first.ran, first.correct, first.errors) == (3, 3, 1, 1)
    rows = Store(db).results(first.run_id)
    assert rows["a3"]["correct"] is None and "429" in rows["a3"]["error"]
    assert rows["a2"]["correct"] == 0 and rows["a1"]["latency_ms"] == 7
    assert ("a3", "mockllm/model", {"k": 1}) in s.calls

    s.down = False
    again = run(s, "mockllm/model", db=db, project_dir=tmp_path)
    assert (again.run_id, again.ran, again.correct, again.errors) == (first.run_id, 1, 2, 0)


def test_uncommitted_changes_are_part_of_the_sha(tmp_path):
    def git(*a):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    f = tmp_path / "prompt.yml"
    f.write_text("a")
    git("init")
    git("add", ".")
    git("commit", "-m", "x")
    clean = git_sha(tmp_path)
    f.write_text("b")
    dirty = git_sha(tmp_path)
    f.write_text("c")
    assert dirty.startswith(clean + "-") and git_sha(tmp_path) not in (clean, dirty)


def test_fingerprint_ignores_line_endings(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"x\r\ny\r\n")
    b.write_bytes(b"x\ny\n")
    assert fingerprint(a) == fingerprint(b)
