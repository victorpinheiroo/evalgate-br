import json

import pytest

from evalgate.judge import (
    Item,
    JudgeSuite,
    calibrate,
    collect,
    draw,
    read_labels,
    sheet,
    write_sample,
)
from evalgate.store import Store
from evalgate.suite import Case


class Project:
    name, version = "p", "1"

    def cases(self):
        return [Case("a", "Qual?", None), Case("b", "Quanto?", None)]

    def judge_item(self, case, detail):
        if case.id == "b":
            return None  # fixed rules are enough
        return {"question": case.input, "reference": "Art. 1", "answer": detail["text"]}


def items(n, model="m"):
    return [Item(f"q{i:02}|{model}", f"p{i}", "lei", f"r{i}") for i in range(n)]


def test_collect_takes_passing_answers_from_each_models_newest_run(tmp_path):
    store = Store(tmp_path / "r.sqlite")
    for run, model, ok, text in [("1", "x", 1, "old"), ("2", "x", 1, "new"), ("3", "y", 0, "bad")]:
        store.ensure_run(run, "p@1", model, label="main")
        for case in "ab":
            store.record(run, case, ok, 1.0, "resposta", None, 1, {"text": text})
    assert [(i.id, i.answer) for i in collect(Project(), store, "main")] == [("a|x", "new")]


@pytest.mark.parametrize(
    ("output", "ok"),
    [
        ('{"motivo": "bate com o art. 1", "correta": true}', True),
        ('```json\n{"motivo": "diz \\"sempre\\"", "correta": false}\n```', False),
        ('O formato {"correta": true} seria... {"motivo": "x", "correta": false}', False),
    ],
)
def test_judge_output_is_parsed(output, ok):
    assert JudgeSuite("p", items(1)).score(Case("a", "", None), output).correct is ok


def test_no_verdict_is_an_error():
    with pytest.raises(ValueError, match="no verdict"):
        JudgeSuite("p", items(1)).score(Case("a", "", None), "Não sei dizer.")


def test_version_follows_the_answers():
    a, b = items(2), items(2)
    b[1] = Item(b[1].id, "p1", "lei", "outra")
    assert JudgeSuite("p", a).version != JudgeSuite("p", b).version


def test_draw_balances_the_strata():
    pool = items(100)
    one = {i.id: k >= 10 for k, i in enumerate(pool)}
    two = {i.id: k >= 20 for k, i in enumerate(pool)}
    got = draw(pool, {"one": one, "two": two}, 30)
    sizes = {k: (s["size"], len(s["sample"])) for k, s in got["strata"].items()}
    assert sizes == {"all wrong": (10, 10), "split": (10, 10), "all correct": (80, 10)}
    assert len({i.id for i in got["items"]}) == 30


def test_draw_prefers_answers_not_labelled_before():
    pool = items(20)
    votes = {"j": {i.id: k >= 3 for k, i in enumerate(pool)}}
    before = {i.id for i in draw(pool, votes, 8)["items"]}
    again = draw(pool, votes, 8, avoid=frozenset(before))
    reused = {i.id for i in again["items"]} & before
    assert reused == {i.id for i in pool[:3]}  # that stratum has nothing else


def test_calibration_weighs_the_sample_back_to_all_answers():
    # 90 answers called correct (1 of 10 sampled is really wrong), 10 called wrong (8 of 10 are).
    strata = {
        "all correct": {"size": 90, "sample": [f"c{i}" for i in range(10)]},
        "all wrong": {"size": 10, "sample": [f"w{i}" for i in range(10)]},
    }
    judge = {i: i[0] == "c" for s in strata.values() for i in s["sample"]}
    person = judge | {"c0": False, "w0": True, "w1": True}
    got, (lo, hi) = calibrate(strata, person, judge)
    assert got.agreement == pytest.approx((81 + 8) / 100)
    assert got.caught == pytest.approx(8 / 17) and got.false_alarm == pytest.approx(2 / 83)
    chance = 0.83 * 0.90 + 0.17 * 0.10
    assert got.kappa == pytest.approx((0.89 - chance) / (1 - chance))
    assert lo < got.kappa < hi


def test_perfect_agreement_with_a_single_class_is_defined():
    strata = {"all correct": {"size": 5, "sample": ["a", "b"]}}
    got, _ = calibrate(strata, {"a": True, "b": True}, {"a": True, "b": True})
    assert (got.kappa, got.caught, got.false_alarm) == (1.0, None, 0.0)


def test_the_sheet_is_blind_escaped_and_reads_back(tmp_path):
    pool = [Item("q1|databricks/secret", "a < b?", "lei", "<script>x</script>"), *items(1)]
    html = sheet(pool)
    assert "secret" not in html and "<script>x" not in html and "a &lt; b?" in html
    write_sample(tmp_path, {"strata": {}, "items": pool})
    sample = json.loads((tmp_path / "sample.json").read_text(encoding="utf-8"))
    labels = tmp_path / "labels.json"
    labels.write_text('{"1": {"ok": false, "nota": "x"}, "2": {"pular": true}}')
    assert read_labels(sample, labels) == {"q1|databricks/secret": False}
