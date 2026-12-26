"""evalgate command line.

evalgate run --suite evalgate.suites.ncm:NcmSuite --model databricks/databricks-gpt-oss-20b
evalgate run --suite evalgate.suites.ncm:NcmSuite --all-models
evalgate runs
evalgate diff <baseline run> <new run>   exit 1 on a significant regression, 2 if inconclusive
evalgate gate --suite ... --model ... --label pr-12           run, then diff against main

Run it from the project being evaluated: suites are importable from that directory, and
runs/runs.sqlite and logs/ are created there (--db puts several projects in one file).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from evalgate.diff import ALPHA, EXIT, RETRY, compare, markdown
from evalgate.providers import all_models
from evalgate.runner import DB, load_suite, run
from evalgate.store import Store


def baseline(store: Store, base: str, head_id: str) -> str | None:
    """`base` is a run id, or a label whose latest run is wanted."""
    if base in {r["run_id"] for r in store.runs()}:
        return base
    head = store.run(head_id)
    return store.latest(head["suite"].partition("@")[0], base, head["model"])


def report(store: Store, label: str, head_id: str, alpha: float, out: Path | None) -> int:
    """Compare, print, optionally write the comment."""
    base = baseline(store, label, head_id)
    if base is None:
        name = store.run(head_id)["suite"].partition("@")[0]
        text = (
            f"<!-- evalgate:{name} -->\n### evalgate: {name}, **no baseline**\n\n"
            f"No run labelled `{label}` to compare with.\n"
        )
        status = "inconclusive"
    else:
        result = compare(store, base, head_id, alpha)
        text, status = markdown(result), result.status
    print(text)
    if out:
        out.write_text(text, encoding="utf-8", newline="\n")
    return EXIT[status]


def gate(a: argparse.Namespace) -> int:
    suite = load_suite(a.suite)
    res = run(suite, a.model, a.label, db=a.db)
    if res.errors:  # free tiers drop requests: one more try for the cases that errored
        res = run(suite, a.model, a.label, db=a.db)
    print(f"{res.correct}/{res.total} correct, {res.errors} errors (run {res.run_id})")
    store = Store(a.db)
    base = baseline(store, a.baseline, res.run_id)
    broke = set(compare(store, base, res.run_id).critical) if base else set()
    if broke:
        print(f"asking {len(broke)} critical case(s) again: {', '.join(sorted(broke))}")
        run(suite, a.model, f"{a.label}-{RETRY}", db=a.db, only=broke, attempt=RETRY)
    return report(store, a.baseline, res.run_id, a.alpha, a.markdown)


def judge(a) -> int:
    from evalgate.judge import (
        JudgeSuite,
        calibrate,
        collect,
        draw,
        read_labels,
        verdicts,
        write_sample,
    )

    suite, store = load_suite(a.suite), Store(a.db)
    if a.action == "calibrate":
        sample = json.loads(a.sample.read_text(encoding="utf-8"))
        labels = read_labels(sample, a.labels)
        wrong = sum(not ok for ok in labels.values())
        print(f"{len(labels)} labelled, {wrong} wrong")
        for m in a.judge:
            got, (lo, hi) = calibrate(sample["strata"], labels, verdicts(store, suite.name, m))
            caught, alarm = (
                "n/a" if x is None else f"{x:.0%}" for x in (got.caught, got.false_alarm)
            )
            print(
                f"{m}: agreement {got.agreement:.0%}, kappa {got.kappa:.2f} "
                f"(95% CI {lo:.2f} to {hi:.2f}), wrong answers caught {caught}, "
                f"correct answers flagged {alarm} (n={got.n})"
            )
        return 0

    items = collect(suite, store, a.label)
    if a.action == "sample":
        avoid = set()
        for x in a.avoid:
            path = Path(x)
            known = json.loads(path.read_text(encoding="utf-8")) if path.suffix == ".json" else None
            avoid.update(known["order"] if known else [x])
        judges = {m: verdicts(store, suite.name, m) for m in a.judge}
        drawn = draw(items, judges, a.n, a.seed, frozenset(avoid))
        write_sample(a.out, drawn)
        for k, s in drawn["strata"].items():
            print(f"{k}: {len(s['sample'])} of {s['size']}")
        return 0

    failed = 0
    for m in a.judge:
        res = run(JudgeSuite(suite.name, items), m, a.label, db=a.db)
        print(f"{m}: {res.correct}/{res.total} judged correct, {res.errors} errors ({res.run_id})")
        failed += res.errors > 0
    return 1 if failed else 0


def leaderboard(a) -> int:
    from evalgate.leaderboard import build, export

    if a.action == "build":
        for path in build(a.source, a.out):
            print(path)
        return 0
    missing = [str(db) for db in a.db if not db.exists()]
    if missing:
        print(f"no such database: {', '.join(missing)}", file=sys.stderr)
        return 2
    snapshot = export(a.db, a.label or ["main"])
    a.source.mkdir(parents=True, exist_ok=True)
    text = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    text = text.replace('"cases":', '\n"cases":').replace('},"', '},\n"')  # reviewable diffs
    (a.source / "results.json").write_text(text + "\n", encoding="utf-8", newline="\n")
    for name, suite in snapshot.items():
        print(f"{name}@{suite['version']}: {len(suite['models'])} models")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="evalgate")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a suite against one or more models (resumes)")
    r.add_argument("--suite", required=True, help="module:Class")
    g = r.add_mutually_exclusive_group(required=True)
    g.add_argument("--model", action="append", help="provider/model (repeatable)")
    g.add_argument("--all-models", action="store_true")
    r.add_argument("--provider", help="with --all-models: only this provider")
    r.add_argument("--label")
    r.add_argument("--limit", type=int)
    r.add_argument(
        "--repeat", type=int, help="N independent runs without cache, to measure the noise"
    )
    ls = sub.add_parser("runs", help="list recorded runs")
    d = sub.add_parser("diff", help="paired comparison of two runs; the exit code is the gate")
    d.add_argument("base", help="run id, or a label such as main: its latest run")
    d.add_argument("head", help="run id")
    gt = sub.add_parser("gate", help="run a suite and compare it with the baseline (for CI)")
    gt.add_argument("--suite", required=True, help="module:Class")
    gt.add_argument("--model", required=True)
    gt.add_argument("--label", required=True, help="for this run, e.g. pr-12")
    gt.add_argument("--baseline", default="main", help="label or run id")
    for c in (d, gt):
        c.add_argument("--alpha", type=float, default=ALPHA)
        c.add_argument("--markdown", type=Path, help="also write the pull request comment here")
    for c in (r, ls, d, gt):
        c.add_argument("--db", type=Path, default=DB)
    lb = sub.add_parser("leaderboard", help="the public page")
    lbs = lb.add_subparsers(dest="action", required=True)
    ex = lbs.add_parser("export", help="snapshot recorded runs into results.json")
    ex.add_argument("--db", type=Path, action="append", required=True, help="repeatable")
    ex.add_argument("--label", action="append", help="runs to accept (default: main)")
    bd = lbs.add_parser("build", help="build the static page from the snapshot")
    bd.add_argument("--out", type=Path, default=Path("site"))
    for c in (ex, bd):
        c.add_argument("--source", type=Path, default=Path("leaderboard"))
    jd = sub.add_parser("judge", help="LLM judge for answers fixed rules cannot check")
    jds = jd.add_subparsers(dest="action", required=True)
    jr = jds.add_parser("run", help="judge the answers of every model's latest labelled run")
    js = jds.add_parser("sample", help="draw answers for a person to label")
    js.add_argument("-n", type=int, default=30)
    jc = jds.add_parser("calibrate", help="compare the judges with the person's labels")
    jc.add_argument("--labels", type=Path, required=True, help="the labelling sheet's result")
    for c in (jr, js, jc):
        c.add_argument("--suite", required=True, help="module:Class")
        c.add_argument("--judge", action="append", required=True, help="provider/model, repeatable")
        c.add_argument("--db", type=Path, default=DB)
    jr.add_argument("--label", default="main", help="judge the runs with this label")
    js.add_argument("--label", default="main")
    js.add_argument("--seed", type=int, default=7)
    js.add_argument(
        "--avoid", action="append", default=[], help="item or case id, or an earlier sample.json"
    )
    js.add_argument("--out", type=Path, default=Path("evals/judge"))
    jc.add_argument("--sample", type=Path, default=Path("evals/judge/sample.json"))
    a = p.parse_args(argv)

    if a.cmd == "leaderboard":
        return leaderboard(a)

    if a.cmd == "runs":
        for row in Store(a.db).runs():
            print(
                row["run_id"],
                row["suite"],
                row["model"],
                row["git_sha"],
                row["label"] or "",
                row["created_at"],
            )
        return 0

    if a.cmd == "diff":
        return report(Store(a.db), a.base, a.head, a.alpha, a.markdown)

    sys.path.insert(0, os.getcwd())
    if a.cmd == "gate":
        return gate(a)

    if a.cmd == "judge":
        return judge(a)

    suite = load_suite(a.suite)
    models = a.model or all_models(a.provider)
    failed = 0
    attempts = [f"r{i + 1}" for i in range(a.repeat)] if a.repeat else [None]
    jobs = [(m, n) for m in models for n in attempts]
    for m, n in jobs:
        try:
            res = run(suite, m, a.label, db=a.db, limit=a.limit, attempt=n)
        except Exception as e:  # one provider down must not stop the others
            print(f"{m}: FAILED {type(e).__name__}: {e}", file=sys.stderr)
            failed += 1
            continue
        print(
            f"{m}: {res.correct}/{res.total} correct, {res.errors} errors "
            f"(ran {res.ran}, run {res.run_id})"
        )
    return 1 if failed == len(jobs) else 0


if __name__ == "__main__":
    sys.exit(main())
