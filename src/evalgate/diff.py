"""Did it get worse? Paired comparison of two runs of the same suite.

Both runs answered the same cases, so only the cases that flipped carry information. With b cases
that broke and c that were fixed, the exact McNemar test asks how likely it is to see b or more
breaks among b + c flips if each flip were a coin toss.

The gate's question has a direction ("is this pull request worse?"), so the test is one-sided. At
alpha 0.05 it takes at least 5 breaks with nothing fixed: 2 flips out of 60 are noise.

That test cannot see a behaviour covered by 4 cases disappear. Cases marked critical follow a
second rule: one that breaks is asked again, and failing twice blocks. The second attempt is a run
of its own, "<run id>-retry".
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from math import comb, sqrt
from typing import Literal

from evalgate.store import Store

ALPHA = 0.05
RETRY = "retry"  # attempt name of the second try
MAX_MISSING = 0.05  # share of the baseline's cases without a verdict in the new run
Z = 1.959964

Status = Literal["pass", "regression", "inconclusive"]
EXIT = {"pass": 0, "regression": 1, "inconclusive": 2}


def mcnemar_worse(broke: int, fixed: int) -> float:
    """One-sided exact p-value: P(X >= broke), X ~ Binomial(broke + fixed, 1/2)."""
    n = broke + fixed
    return sum(comb(n, k) for k in range(broke, n + 1)) / 2**n


def difference_ci(broke: int, fixed: int, n: int) -> tuple[float, float]:
    """95% interval for the change in accuracy (Agresti-Min: adds half a flip to each side)."""
    b, c, m = broke + 0.5, fixed + 0.5, n + 2
    d = (c - b) / m
    se = sqrt((b + c) - (c - b) ** 2 / m) / m
    return max(-1.0, d - Z * se), min(1.0, d + Z * se)


@dataclass
class Diff:
    suite: str
    base: dict
    head: dict
    n: int  # cases with a verdict in both runs
    base_correct: int
    head_correct: int
    broke: list[tuple[str, str, str]]  # (case, base answer, head answer)
    fixed: list[tuple[str, str, str]]
    critical: dict[str, bool | None]  # critical cases that broke -> passed the second attempt?
    missing: list[str]  # baseline cases with no verdict in the new run
    p: float
    ci: tuple[float, float]
    status: Status
    notes: list[str] = field(default_factory=list)


def compare(
    store: Store, base_id: str, head_id: str, alpha: float = ALPHA, max_missing: float = MAX_MISSING
) -> Diff:
    base, head = store.run(base_id), store.run(head_id)
    name = base["suite"].partition("@")[0]
    if name != head["suite"].partition("@")[0]:
        raise ValueError(f"different suites: {base['suite']} and {head['suite']}")

    def verdicts(run_id: str) -> dict:
        return {k: r for k, r in store.results(run_id).items() if r["correct"] is not None}

    b, h = verdicts(base_id), verdicts(head_id)
    both = sorted(b.keys() & h.keys())
    missing = sorted(b.keys() - h.keys())

    def flips(was: int) -> list[tuple[str, str, str]]:
        return [
            (i, b[i]["answer"] or "", h[i]["answer"] or "")
            for i in both
            if b[i]["correct"] == was and h[i]["correct"] == 1 - was
        ]

    broke, fixed = flips(1), flips(0)

    def is_critical(row) -> bool:
        return bool(json.loads(row["meta"] or "{}").get("critical"))

    retried = store.results(f"{head_id}-{RETRY}")
    critical = {}
    for case, *_ in broke:
        if is_critical(h[case]) or is_critical(b[case]):
            again = retried[case]["correct"] if case in retried else None
            critical[case] = None if again is None else bool(again)

    p = mcnemar_worse(len(broke), len(fixed))
    if p < alpha or False in critical.values():
        status: Status = "regression"  # already proven on the cases that did run
    elif (
        not both
        or len(missing) > max_missing * len(b)
        or None in critical.values()
        or any(is_critical(b[i]) for i in missing)
    ):
        status = "inconclusive"
    else:
        status = "pass"

    notes = []
    if base["suite"] != head["suite"]:
        notes.append(f"The golden set or its scoring changed: {base['suite']} -> {head['suite']}.")
    if base["model"] != head["model"]:
        notes.append(f"The model changed: {base['model']} -> {head['model']}.")
    if missing:
        listed = ", ".join(missing) if len(missing) <= 10 else f"{len(missing)} cases"
        notes.append(f"No verdict in the new run: {listed}.")
        rows = store.results(head_id)
        errors = Counter(rows[i]["error"] for i in missing if i in rows and rows[i]["error"])
        if errors:  # usually the provider is down: say so, instead of leaving it to the logs
            text, times = errors.most_common(1)[0]
            notes.append(f"Most common error, {times} of {len(missing)}: `{_cell(text[:200])}`")
    old, new = json.loads(base["prompts"] or "{}"), json.loads(head["prompts"] or "{}")
    changed = [k for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)]
    if changed:
        notes.append(f"Prompts changed: {', '.join(changed)}.")
    return Diff(
        suite=name,
        base=dict(base),
        head=dict(head),
        n=len(both),
        base_correct=sum(b[i]["correct"] for i in both),
        head_correct=sum(h[i]["correct"] for i in both),
        broke=broke,
        fixed=fixed,
        critical=critical,
        missing=missing,
        p=p,
        ci=difference_ci(len(broke), len(fixed), len(both)),
        status=status,
        notes=notes,
    )


HEADLINE = {
    "pass": "no regression found",
    "regression": "**regression, blocked**",
    "inconclusive": "**inconclusive: cases without a verdict**",
}


SECOND = {False: "**failed twice**", True: "passed the second try", None: "not asked again"}


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "/")[:80]


def markdown(d: Diff) -> str:
    """The pull request comment. The first line is the marker used to update it in place."""

    def run(r: dict) -> str:
        model = r["model"].rpartition("/")[2]
        return f"`{model}` at `{r['git_sha']}`"

    out = [
        f"<!-- evalgate:{d.suite} -->",
        f"### evalgate: {d.suite}, {HEADLINE[d.status]}",
        "",
        "| | correct |",
        "| --- | --- |",
        f"| baseline, {run(d.base)} | {d.base_correct}/{d.n} |",
        f"| this change, {run(d.head)} | {d.head_correct}/{d.n} |",
        "",
        f"{len(d.broke)} broke, {len(d.fixed)} fixed. Exact McNemar, one-sided: p = {d.p:.3f}. "
        f"Change in accuracy: {100 * (d.head_correct - d.base_correct) / max(d.n, 1):+.1f} points "
        f"(95% CI {100 * d.ci[0]:+.1f} to {100 * d.ci[1]:+.1f}).",
    ]
    if d.broke or d.fixed:
        out += ["", "| case | flip | baseline | this change |", "| --- | --- | --- | --- |"]
        for i, x, y in d.broke:
            kind = f"broke, critical: {SECOND[d.critical[i]]}" if i in d.critical else "broke"
            out.append(f"| {i} | {kind} | {_cell(x)} | {_cell(y)} |")
        out += [f"| {i} | fixed | {_cell(x)} | {_cell(y)} |" for i, x, y in d.fixed]
    if d.critical:
        out += ["", "A critical case that fails twice in a row blocks on its own."]
    if d.notes:
        out += ["", *(f"- {n}" for n in d.notes)]
    return "\n".join(out) + "\n"
