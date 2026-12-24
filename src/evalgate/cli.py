"""evalgate command line.

evalgate run --suite evalgate.suites.ncm:NcmSuite --model databricks/databricks-gpt-oss-20b
evalgate run --suite evalgate.suites.ncm:NcmSuite --all-models
evalgate runs
evalgate diff <baseline run> <new run>   exit 1 on a significant regression, 2 if inconclusive

Run it from the project being evaluated: suites are importable from that directory, and
runs/runs.sqlite and logs/ are created there (--db puts several projects in one file).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from evalgate.diff import ALPHA, EXIT, compare, markdown
from evalgate.providers import all_models
from evalgate.runner import DB, load_suite, run
from evalgate.store import Store


def diff(a: argparse.Namespace) -> int:
    store = Store(a.db)
    base = a.base
    if base not in {r["run_id"] for r in store.runs()}:
        head = store.run(a.head)
        base = store.latest(head["suite"].partition("@")[0], head["model"], a.base)
        if base is None:
            print(f"no baseline: no run labelled {a.base!r} for {head['model']}", file=sys.stderr)
            return EXIT["inconclusive"]
    result = compare(store, base, a.head, a.alpha)
    text = markdown(result)
    print(text)
    if a.markdown:
        a.markdown.write_text(text, encoding="utf-8", newline="\n")
    return EXIT[result.status]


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
    ls = sub.add_parser("runs", help="list recorded runs")
    d = sub.add_parser("diff", help="paired comparison of two runs; the exit code is the gate")
    d.add_argument("base", help="run id, or a label such as main: its latest run for HEAD's model")
    d.add_argument("head", help="run id")
    d.add_argument("--alpha", type=float, default=ALPHA)
    d.add_argument("--markdown", type=Path, help="also write the pull request comment here")
    for c in (r, ls, d):
        c.add_argument("--db", type=Path, default=DB)
    a = p.parse_args(argv)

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
        return diff(a)

    sys.path.insert(0, os.getcwd())
    suite = load_suite(a.suite)
    models = a.model or all_models(a.provider)
    failed = 0
    for m in models:
        try:
            res = run(suite, m, a.label, db=a.db, limit=a.limit)
        except Exception as e:  # one provider down must not stop the others
            print(f"{m}: FAILED {type(e).__name__}: {e}", file=sys.stderr)
            failed += 1
            continue
        print(
            f"{m}: {res.correct}/{res.total} correct, {res.errors} errors "
            f"(ran {res.ran}, run {res.run_id})"
        )
    return 1 if failed == len(models) else 0


if __name__ == "__main__":
    sys.exit(main())
