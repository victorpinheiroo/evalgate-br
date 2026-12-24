# evalgate-br

A free-model leaderboard for real Portuguese-language data tasks, and the CI gate that blocks a
pull request when a prompt change makes things measurably worse.

> Status: milestone 2 of 5. The runner works and the two projects it exists for plug into it.
> Next: paired McNemar diff, PR comment and blocking gate. "Eval gate" is the common name of the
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
evalgate-br = { git = "https://github.com/victorpinheiroo/evalgate-br", tag = "v0.2.0" }
```

Then, from the project's directory: `uv run evalgate run --suite package.module:Class --all-models`.

## How a run is recorded

- One row per case in `runs/runs.sqlite`, written as the case finishes. Running the same thing
  again resumes: only missing or errored cases are sent.
- "The same thing" is suite, golden-set content, model, git sha (including uncommitted changes) and
  prompt versions with a hash of their content.
- A provider failure is an error, not a wrong answer. It is retried on the next run.

Evaluation is built on Inspect; [ADR 1](docs/adr/0001-evaluation-library.md) says why.
