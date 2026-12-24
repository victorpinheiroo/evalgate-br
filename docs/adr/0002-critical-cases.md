# ADR 2: critical cases block on their own

Date: 2026-12-24. Status: accepted.

## Context

The gate blocks on a one-sided exact McNemar test at 0.05, which needs at least 5 broken cases with
none fixed. [macro-sql-br#3](https://github.com/victorpinheiroo/macro-sql-br/pull/3) showed what
that misses: a prompt telling the model to always answer made it stop asking "which Selic?" and
return one of two different numbers. Two cases broke, one unrelated case was fixed, p = 0.50, and
the gate passed it. The golden set has only 4 questions on asking back, so breaking all of them
would have passed too.

Models are not deterministic at temperature 0 either: the same prompts on the same model gave 3
different verdicts out of 62 on reforma-tributaria. Blocking on any single flip would be noise.

## Decision

- An adapter marks a case `critical` when the correct behaviour is to ask back, decline or say the
  number does not exist.
- When a critical case that passed on the baseline breaks, the gate asks it again, bypassing every
  cache. Failing twice blocks. Passing the second time does not count against the change.
- A critical case with no verdict makes the result inconclusive, never a pass.
- Every other case still follows McNemar alone.

## Consequences

- The rule is not a significance test. It trades some false alarms for catching rare behaviours;
  `evalgate run --repeat N` measures how many. First measurement, macro-sql on qwen35-122b: over 6
  uncached runs the 9 critical cases never changed verdict.
- A baseline that passed a critical case by luck can cause a false alarm.
