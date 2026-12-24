# evalgate-br

A free-model leaderboard for real Portuguese-language data tasks, and the CI gate that blocks a
pull request when a prompt change makes things measurably worse.

> Status: milestone 3 of 5. The runner, the paired diff and the GitHub Action work; wiring the gate
> into the two projects' pull requests is next, then the public leaderboard. "Eval gate" is the common name of the
> pattern; this project is not related to the EvalGate product.

## What it evaluates

Evalgate knows nothing about the projects it evaluates. Each one keeps its own adapter and installs
evalgate as a dev dependency pinned to a tag.

| suite | project | cases | a case is correct when |
| --- | --- | --- | --- |
| `macrosql.evalgate_suite:MacroSqlSuite` | [macro-sql-br](https://github.com/victorpinheiroo/macro-sql-br) | 43 | the route matches and the number is within the published figure's tolerance |
| `rtc.evalgate_suite:ReformaSuite` | [reforma-tributaria-assistant](https://github.com/victorpinheiroo/reforma-tributaria-assistant) | 62 | the outcome matches, an expected article is cited, and the calculator's amounts reach the answer |
| `evalgate.suites.ncm:NcmSuite` | this repo (demo) | 20 | the NCM code extracted is exact |

All scoring is deterministic: no LLM judge decides whether a case passed.

## First results

Databricks Free Edition models, deterministic scoring, 24 December 2026.

| model | macro-sql (43) | reforma-tributaria (62) |
| --- | --- | --- |
| qwen35-122b-a10b | **42** | **52** |
| llama-4-maverick | 41 | 45 |
| gpt-oss-120b | 40 | |
| qwen3-next-80b-a3b-instruct | 40 | |
| gemma-3-12b | 37 | |
| gpt-oss-20b | 36 | |
| llama-3-3-70b-instruct | 33 | |
| llama-3-1-8b-instruct | 9 | |

Where the projects had already published results (all of macro-sql, qwen35 on reforma-tributaria),
evalgate reproduces them case by case: 406 verdicts, 0 differences. Those model responses came
mostly from the projects' caches, so this checks the scoring and the plumbing, not model stability.

## The gate

`evalgate diff` compares two runs on the cases they share. Only flips count: with 5 cases broken and
none fixed, the exact one-sided McNemar test gives p = 0.031 and the gate blocks; 2 flips are noise.
Exit codes: 0 pass, 1 significant regression, 2 inconclusive (no baseline, or over 5% of the cases
without a verdict).

[action.yml](action.yml) does this in a workflow: runs on `main` record the baseline on the
repository's `evalgate` branch, pull requests are compared with it, commented on and blocked.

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
own pipeline answers). See [suite.py](src/evalgate/suite.py).

```toml
[dependency-groups]
dev = ["evalgate-br"]

[tool.uv.sources]
evalgate-br = { git = "https://github.com/victorpinheiroo/evalgate-br", tag = "v0.3.0" }
```

Then, from the project's directory: `uv run evalgate run --suite package.module:Class --all-models`.

## How a run is recorded

- One row per case in `runs/runs.sqlite`, written as the case finishes. Running the same thing
  again resumes: only missing or errored cases are sent.
- "The same thing" is suite, golden-set content, model, git sha (including uncommitted changes) and
  prompt versions with a hash of their content.
- A provider failure is an error, not a wrong answer. It is retried on the next run.

Evaluation is built on Inspect; [ADR 1](docs/adr/0001-evaluation-library.md) says why.
