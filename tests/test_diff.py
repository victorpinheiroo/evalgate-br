"""The gate's statistics and exit codes, on runs written by hand."""

import pytest

from evalgate.cli import main
from evalgate.diff import compare, difference_ci, markdown, mcnemar_worse
from evalgate.store import Store
from evalgate.suite import Case, Verdict


def write(
    store, run_id, verdicts, label="main", suite="s@1", model="m/x", prompts=None, critical=()
):
    """verdicts: "1" right, "0" wrong, "e" provider error, one character per case."""
    store.ensure_run(run_id, suite, model, "abc", prompts, label)
    for i, v in enumerate(verdicts):
        correct = None if v == "e" else v == "1"
        error = "429" if v == "e" else None
        meta = {"critical": i in critical}
        store.record(run_id, f"c{i:02}", correct, None, f"a{v}", error, 1, meta)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "r.sqlite")


def test_mcnemar_matches_hand_computed_values():
    assert mcnemar_worse(0, 0) == 1
    assert mcnemar_worse(5, 0) == 1 / 32
    assert mcnemar_worse(4, 0) == 1 / 16
    assert mcnemar_worse(8, 2) == pytest.approx(56 / 1024)  # (45 + 10 + 1) / 2^10
    assert mcnemar_worse(0, 9) == 1  # improvements never block


def test_interval_contains_the_difference_and_is_symmetric():
    lo, hi = difference_ci(6, 1, 60)
    assert lo < -5 / 60 < hi and hi < 0.01
    assert difference_ci(1, 6, 60) == pytest.approx((-hi, -lo))


def test_two_flips_in_sixty_are_noise_and_five_are_not(store):
    write(store, "base", "1" * 60)
    write(store, "two", "00" + "1" * 58, "pr")
    write(store, "five", "0" * 5 + "1" * 55, "pr")
    assert compare(store, "base", "two").status == "pass"
    d = compare(store, "base", "five")
    assert d.status == "regression" and [f[0] for f in d.broke] == [f"c0{i}" for i in range(5)]


def test_missing_verdicts_are_inconclusive_but_never_hide_a_regression(store):
    write(store, "base", "1" * 40)
    write(store, "outage", "e" * 3 + "1" * 37, "pr")
    write(store, "few", "ee" + "1" * 38, "pr")
    write(store, "both", "e" * 10 + "0" * 6 + "1" * 24, "pr")
    assert compare(store, "base", "outage").status == "inconclusive"
    few = compare(store, "base", "few")
    assert few.status == "pass" and few.n == 38 and few.missing == ["c00", "c01"]
    assert compare(store, "base", "both").status == "regression"


def test_different_suites_cannot_be_compared(store):
    write(store, "a", "1", suite="s@1")
    write(store, "b", "1", suite="t@1")
    with pytest.raises(ValueError):
        compare(store, "a", "b")


def test_comment_lists_flips_and_what_changed(store):
    write(store, "base", "1101", prompts={"p": "1"})
    write(store, "head", "1011", "pr", suite="s@2", prompts={"p": "2"})
    text = markdown(compare(store, "base", "head"))
    assert text.startswith("<!-- evalgate:s -->")
    assert "| c01 | broke | a1 | a0 |" in text and "| c02 | fixed | a0 | a1 |" in text
    assert "Prompts changed: p." in text and "s@1 -> s@2" in text


def test_cli_uses_the_latest_main_run_and_returns_the_gate_code(store, tmp_path, capsys):
    db = ["--db", str(store.path)]
    write(store, "old", "0" * 10)
    write(store, "base", "1" * 10)
    write(store, "other", "0" * 10, model="m/y")
    write(store, "bad", "0" * 6 + "1" * 4, "pr")
    write(store, "good", "0" + "1" * 9, "pr")
    write(store, "alone", "1", "pr", suite="t@1")
    write(store, "swap", "1" * 10, "pr", model="m/z")
    out = tmp_path / "c.md"
    assert main(["diff", "main", "bad", "--markdown", str(out), *db]) == 1
    assert "10/10" in out.read_text(encoding="utf-8")
    assert main(["diff", "main", "good", *db]) == 0
    capsys.readouterr()
    assert main(["diff", "main", "swap", *db]) == 0  # against the newest main run, m/y
    assert "The model changed: m/y -> m/z." in capsys.readouterr().out
    assert main(["diff", "main", "alone", *db]) == 2
    assert "no baseline" in capsys.readouterr().out


def test_gate_runs_then_compares_with_main(tmp_path, monkeypatch):
    from evalgate.suites.ncm import NcmSuite

    monkeypatch.chdir(tmp_path)
    args = ["--suite", "evalgate.suites.ncm:NcmSuite", "--model", "mockllm/model"]
    gate = ["gate", *args, "--label", "pr-1", "--markdown", "c.md"]
    db = Store(tmp_path / "runs" / "runs.sqlite")
    assert main(gate) == 2 and "no baseline" in (tmp_path / "c.md").read_text()
    # A main run that got 6 right: the mock model gets none, so the gate must block.
    write(db, "m", "", suite="ncm-extract@0", model="mockllm/model")
    for c in NcmSuite().cases()[:6]:
        db.record("m", c.id, True, 1.0, "x", None, 1)
    assert main(gate) == 1 and "blocked" in (tmp_path / "c.md").read_text()


def test_a_critical_case_blocks_only_when_it_fails_twice(store):
    write(store, "base", "1" * 40)  # recorded before the flag existed
    write(store, "head", "00" + "1" * 38, "pr", critical={0})
    assert compare(store, "base", "head").status == "inconclusive"  # never asked again
    write(store, "head-retry", "0", "pr-retry", critical={0})
    d = compare(store, "base", "head")
    assert d.status == "regression" and d.critical == {"c00": False} and d.p > 0.05
    assert "| c00 | broke, critical: **failed twice** | a1 | a0 |" in markdown(d)
    assert "| c01 | broke | a1 | a0 |" in markdown(d)

    write(store, "noisy", "0" + "1" * 39, "pr", critical={0})
    write(store, "noisy-retry", "1", "pr-retry", critical={0})
    assert compare(store, "base", "noisy").status == "pass"


def test_a_critical_case_without_a_verdict_is_inconclusive(store):
    write(store, "base", "1" * 40, critical={0})
    write(store, "head", "e" + "1" * 39, "pr", critical={0})
    assert compare(store, "base", "head").status == "inconclusive"
    write(store, "retry-down", "0" + "1" * 39, "pr", critical={0})
    write(store, "retry-down-retry", "e", "pr-retry", critical={0})
    assert compare(store, "base", "retry-down").status == "inconclusive"


class Flaky:
    """One critical case that fails on the attempts listed; remembers when it had to be fresh."""

    name, version = "flaky", "1"

    def __init__(self, fails):
        self.fails, self.asked = fails, []

    def prompts(self):
        return {}

    def cases(self):
        return [Case(f"c{i:02}", "x", "x", critical=i == 0) for i in range(20)]

    async def solve(self, case, model_id):
        if case.id == "c00":
            self.asked.append(self.fresh)
            return "no" if len(self.asked) in self.fails else "x"
        return "x"

    def score(self, case, output):
        return Verdict(output == case.target, 0.0, output)


@pytest.mark.parametrize(("fails", "code"), [({1, 2}, 1), ({1}, 0)])
def test_gate_asks_a_broken_critical_case_again_without_cache(tmp_path, monkeypatch, fails, code):
    monkeypatch.chdir(tmp_path)
    suite = Flaky(fails)
    monkeypatch.setattr("evalgate.cli.load_suite", lambda path: suite)
    write(Store(tmp_path / "runs" / "runs.sqlite"), "m", "1" * 20, suite="flaky@1")
    gate = ["gate", "--suite", "x:Y", "--model", "mockllm/model", "--label", "pr-1"]
    assert main(gate) == code
    assert suite.asked == [False, True]  # 20 cases once, then only c00, bypassing caches


def test_repeat_makes_independent_runs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    suite = Flaky({2})
    monkeypatch.setattr("evalgate.cli.load_suite", lambda path: suite)
    assert main(["run", "--suite", "x:Y", "--model", "mockllm/model", "--repeat", "3"]) == 0
    db = Store(tmp_path / "runs" / "runs.sqlite")
    got = [db.results(r["run_id"])["c00"]["correct"] for r in db.runs()]
    assert got == [1, 0, 1] and suite.asked == [True] * 3


def test_a_provider_outage_is_named_in_the_comment(store):
    write(store, "base", "1" * 20)
    write(store, "head", "e" * 20, "pr")
    d = compare(store, "base", "head")
    assert d.status == "inconclusive"
    assert "- No verdict in the new run: 20 cases." in markdown(d)
    assert "- Most common error, 20 of 20: `429`" in markdown(d)
