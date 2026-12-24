"""evalgate command line.

evalgate run --suite evalgate.suites.ncm:NcmSuite --model databricks/databricks-gpt-oss-20b
evalgate run --suite evalgate.suites.ncm:NcmSuite --all-models
evalgate runs

Run it from the project being evaluated: suites are importable from that directory, and
runs/runs.sqlite and logs/ are created there (--db puts several projects in one file).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from evalgate.providers import all_models
from evalgate.runner import DB, load_suite, run
from evalgate.store import Store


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
    for c in (r, ls):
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
