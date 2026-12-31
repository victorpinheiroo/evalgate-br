import json
from pathlib import Path

import pytest

from evalgate.cli import main
from evalgate.leaderboard import build, export, holm, overall, rank, wilson
from evalgate.providers import all_models
from evalgate.store import Store


def write(store, run_id, model, verdicts, label="main", suite="s@1"):
    store.ensure_run(run_id, suite, model, "sha", {}, label)
    for i, v in enumerate(verdicts):
        ok = None if v == "e" else int(v)
        error = "400" if v == "e" else None
        store.record(run_id, f"c{i:02}", ok, None, "a", error, 1000 * (i + 1))


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "r.sqlite")


def test_wilson_matches_published_values():
    # Newcombe 1998, table I, method 3: 81/263 and 0/20.
    assert wilson(81, 263) == pytest.approx((0.2553, 0.3662), abs=1e-4)
    assert wilson(0, 20) == pytest.approx((0.0, 0.1611), abs=1e-4)


def test_holm_adjusts_and_stays_ordered():
    got = holm({"a": 0.01, "b": 0.04, "c": 0.03})
    assert got == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})


def test_export_keeps_the_newest_accepted_run_of_each_model(store):
    write(store, "old", "p/x", "0" * 10)
    write(store, "new", "p/x", "1" * 10)
    write(store, "noise", "p/x", "0" * 10, label="noise")
    models = export([store.path], ["main"])["s"]["models"]
    assert models["p/x"]["run"] == "new" and models["p/x"]["cases"]["c00"] == [1, 1000]


def test_export_refuses_partial_runs_and_drops_older_golden_sets(store):
    write(store, "v1", "p/x", "1" * 5)
    write(store, "v2", "p/y", "1" * 10, suite="s@2")
    got = export([store.path], ["main"])["s"]
    assert got["version"] == "2" and list(got["models"]) == ["p/y"]
    write(store, "partial", "p/z", "1" * 9, suite="s@2")
    with pytest.raises(ValueError, match="different numbers"):
        export([store.path], ["main"])


def test_rank_compares_with_the_leader_and_counts_unanswered_as_misses(store):
    write(store, "a", "p/best", "1" * 20)
    write(store, "b", "p/close", "0" + "1" * 19)
    write(store, "c", "p/bad", "0" * 8 + "ee" + "1" * 10)
    rows = rank(export([store.path], ["main"])["s"])
    assert [r.model for r in rows] == ["p/best", "p/close", "p/bad"]
    assert rows[0].p is None and rows[1].p == pytest.approx(0.5) and rows[2].p < 0.05
    assert (rows[2].correct, rows[2].unanswered, rows[2].n) == (10, 2, 20)
    assert rows[0].seconds == 10.5


def test_overall_weighs_suites_equally_and_needs_all_of_them(store):
    write(store, "a", "p/x", "1" * 10)
    write(store, "b", "p/x", "10", suite="t@1")
    write(store, "c", "p/y", "1" * 10)
    ranks = {k: rank(v) for k, v in export([store.path], ["main"]).items()}
    assert overall(ranks) == [("p/x", 0.75)]


def test_the_committed_snapshot_builds_both_pages(tmp_path):
    assert main(["leaderboard", "build", "--out", str(tmp_path)]) == 0
    results = json.loads(open("leaderboard/results.json", encoding="utf-8").read())
    models = {m for s in results.values() for m in s["models"]}
    for page in ("index.html", "en/index.html"):
        html = (tmp_path / page).read_text(encoding="utf-8")
        assert html.count('<th scope="row">') == sum(len(s["models"]) for s in results.values())
        assert all(m.split("databricks-")[-1].removeprefix("meta-") in html for m in models)
        assert "{" not in html.split("</style>")[1]  # every placeholder was filled


def test_export_does_not_create_a_missing_database(tmp_path):
    assert main(["leaderboard", "export", "--db", str(tmp_path / "no.sqlite")]) == 2
    assert not (tmp_path / "no.sqlite").exists()


def test_the_page_says_when_a_measured_model_is_retired(tmp_path):
    pt, en = (p.read_text(encoding="utf-8") for p in build(Path("leaderboard"), tmp_path))
    assert "llama-3-1-8b-instruct:</strong> o Databricks desliga este modelo em 31/01/2027" in pt
    assert "Databricks retires this model on 2027-01-31" in en
    assert not any("llama-3-1-8b" in m for m in all_models())  # no new runs
