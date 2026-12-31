# evalgate-br

[Português](README.pt-BR.md) · **[Leaderboard](https://victorpinheiroo.github.io/evalgate-br/en/)**

A free-model leaderboard for real Portuguese-language data tasks, and the CI gate that blocks a
pull request when a prompt change makes things measurably worse.

## Headline numbers

| | |
| --- | --- |
| Best free model tested | qwen35-122b-a10b: 42/43 on economic data, 52/62 on tax law |
| Runner-up | gpt-oss-120b, at **93%** of the leader's accuracy, averaged over the two tasks |
| Planted regression ("always answer") | **blocked**, although accuracy only fell from 42 to 41 of 43 |
| False alarms, same prompt repeated 6 times | **0 of 30** comparisons would have been blocked |

```mermaid
flowchart LR
  A["macro-sql-br<br/>43 questions"] --> R
  C["reforma-tributaria-assistant<br/>62 questions"] --> R
  R["runner<br/>8 free models, retry, resume"] --> S["fixed-rule scoring"]
  S --> DB[("runs.sqlite")]
  DB --> L["leaderboard<br/>GitHub Pages"]
  DB --> G["paired diff<br/>McNemar + critical cases"]
  G --> P["pull request comment<br/>pass / blocked / inconclusive"]
```

The gate is a required check on both projects' pull requests. "Eval gate" is the common name of the
pattern; this project is not related to the EvalGate product.

## What it evaluates

Evalgate knows nothing about the projects it evaluates. Each one keeps its own adapter and installs
evalgate as a dev dependency pinned to a tag.

| suite | project | cases | a case is correct when |
| --- | --- | --- | --- |
| `macrosql.evalgate_suite:MacroSqlSuite` | [macro-sql-br](https://github.com/victorpinheiroo/macro-sql-br) | 43 | the route matches and the number is within the published figure's tolerance |
| `rtc.evalgate_suite:ReformaSuite` | [reforma-tributaria-assistant](https://github.com/victorpinheiroo/reforma-tributaria-assistant) | 62 | the outcome matches, an expected article is cited, and the calculator's amounts reach the answer |
| `evalgate.suites.ncm:NcmSuite` | this repo (demo) | 20 | the NCM code extracted is exact |

All scoring is deterministic: no LLM judge decides whether a case passed. The price is a gap on
reforma-tributaria: an explanation of the law passes on its outcome and citation, without anyone
checking every sentence.

## Leaderboard

**[victorpinheiroo.github.io/evalgate-br](https://victorpinheiroo.github.io/evalgate-br/en/)**
([em português](https://victorpinheiroo.github.io/evalgate-br/)): 8 free models on both suites, with
confidence intervals and a paired test against the leader.

gpt-oss-120b reaches 93% of the accuracy of the best model tested, qwen35-122b-a10b, averaged over
the two suites. On most rows the difference from the leader is not statistically proven: 43 and 62
questions separate good from bad, not first from second.

The page is built from [results.json](leaderboard/results.json), a committed snapshot with the
verdict of every case. To refresh it after new runs:

```bash
uv run evalgate leaderboard export --db ../macro-sql-br/runs/runs.sqlite \
    --db ../reforma-tributaria-assistant/runs/runs.sqlite
uv run evalgate leaderboard build      # writes site/
```

Rate limiting is not measured on its own: the clients retry and the wait counts as model time.

Where the projects had already published results (all of macro-sql, qwen35 on reforma-tributaria),
evalgate reproduces them case by case: 406 verdicts, 0 differences. Those model responses came
mostly from the projects' caches, so this checks the scoring and the plumbing, not model stability.

## The gate

`evalgate diff` compares two runs on the cases they share. Only flips count: with 5 cases broken and
none fixed, the exact one-sided McNemar test gives p = 0.031 and the gate blocks; 2 flips are noise.

That test cannot see a behaviour covered by a handful of cases disappear, so adapters mark those
cases `critical`: asking back, declining, "there is no official number yet". A critical case that
breaks is asked again without cache, and failing twice blocks on its own
([ADR 2](docs/adr/0002-critical-cases.md)).

Exit codes: 0 pass, 1 regression, 2 inconclusive (no baseline, a critical case without a verdict, or
over 5% of all cases without one).

[action.yml](action.yml) does this in a workflow: runs on `main` record the baseline on the
repository's `evalgate` branch, pull requests are compared with it, commented on and blocked.

### Does it work?

- **It blocks a real regression.** [macro-sql-br#3](https://github.com/victorpinheiroo/macro-sql-br/pull/3)
  tells the planner to always answer. Accuracy only went from 42 to 41 of 43 (p = 0.50), but two
  questions that must be asked back failed twice, and the merge is blocked.
- **It lets harmless changes through.** [macro-sql-br#2](https://github.com/victorpinheiroo/macro-sql-br/pull/2)
  adds one example to the prompt: 42 to 43 of 43, nothing broke.
  [macro-sql-br#1](https://github.com/victorpinheiroo/macro-sql-br/pull/1) shortens it: 42 to 41, two
  broke and one was fixed (p = 0.50), none critical. That passes, but it is not proof of no harm: 43
  questions cannot tell a small loss from noise.
- **It stayed quiet on noise.** The unchanged macro-sql prompt, run 6 times without cache on
  qwen35-122b, scored 42, 42, 42, 42, 42 and 41. Three cases changed verdict between runs, none of
  them critical, and none of the 30 baseline/change pairings of those runs would have been blocked.
  Six runs of one model on one suite is a small sample: it shows false alarms are not common, not
  how rare they are. `evalgate run --repeat N` repeats the measurement.

## The judge (experimental)

`evalgate judge` has an LLM read the answers fixed rules cannot check, next to the full text of the
articles, and builds a blind sheet for a person to label a sample. **It has not been calibrated**: the
first round of labels did not hold up against the articles and was discarded, so no agreement figure
and no judge result is reported. It never affects the leaderboard or the gate
([ADR 3](docs/adr/0003-calibrated-judge.md)).

## Limits

- One run per model on the leaderboard, on one provider (Databricks Free Edition). The Gemini client
  has offline tests only; it has not been run against the live API.
- The prompts were developed with the leading model, which may favour it.
- False alarms were measured on one model and one suite.
- The free tier can refuse every call for a while. The gate then reports "inconclusive" and does not
  pass the pull request; it has to be run again.

## Quickstart

```bash
uv sync
uv run evalgate run --suite evalgate.suites.ncm:NcmSuite --model databricks/databricks-gpt-oss-20b
uv run evalgate runs
uv run pytest            # offline
```

Databricks uses the CLI profile (`databricks auth login`). Gemini reads `GEMINI_API_KEY` from the
environment, from the file named by `EVALGATE_ENV_FILE`, or from a git-ignored `.env` (see
`.env.example`). Models and per-provider limits are in
[providers.yml](src/evalgate/providers.yml).

## Write an adapter

A suite is a class with `name`, `version`, `prompts()`, `cases()` and `score(case, output)`, plus
either `system` (one model call per case, made by evalgate) or `async solve(case, model_id)` (your
own pipeline answers, bypassing its response cache when `self.fresh` is true). See
[suite.py](src/evalgate/suite.py).

```toml
[dependency-groups]
dev = ["evalgate-br"]

[tool.uv.sources]
evalgate-br = { git = "https://github.com/victorpinheiroo/evalgate-br", tag = "v0.5.2" }
```

Then, from the project's directory: `uv run evalgate run --suite package.module:Class --all-models`.

## How a run is recorded

- One row per case in `runs/runs.sqlite`, written as the case finishes. Running the same thing
  again resumes: only missing or errored cases are sent.
- "The same thing" is suite, golden-set content, model, git sha (including uncommitted changes) and
  prompt versions with a hash of their content.
- A provider failure is an error, not a wrong answer. It is retried on the next run.

Evaluation is built on Inspect; [ADR 1](docs/adr/0001-evaluation-library.md) says why.
