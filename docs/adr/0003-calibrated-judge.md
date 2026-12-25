# ADR 3: an LLM judge, calibrated and kept out of the gate

Date: 2026-12-25. Status: accepted; calibration pending.

## Context

Fixed rules decide every verdict. On macro-sql they cover the whole answer: a route and a number. On
reforma-tributaria they leave a gap: a question about the law passes when the outcome is right and
an expected article is cited, and nobody checks what the text says about that article. 184 of the
answers on the leaderboard passed this way.

## Decision

- A judge reads only those answers. It gets the question, the full text of the expected and cited
  articles, and the answer, and says whether the answer is correct, with a reason.
- A suite opts in with `judge_item(case, detail)`. Judging is itself a suite, so runs are recorded,
  resumed and cached.
- Judge verdicts are reported apart. They never change a leaderboard score or the gate.
- A judge is trusted only as far as a person agrees with it. 30 answers are labelled by hand, blind
  to the model that wrote them and to what the judges said.
- Wrong answers are rarer than right ones, so the 30 are drawn in equal parts from "every judge says
  correct", "every judge says wrong" and "judges disagree". The report weighs them back to the 184
  answers and gives Cohen's kappa with a bootstrap interval, the share of wrong answers caught and
  the share of correct answers flagged.
- The candidates are gpt-oss-120b and llama-3-3-70b-instruct. qwen35-122b leads the leaderboard and
  would judge its own answers; Inspect also cannot parse the block format it answers in.

## Consequences

- 30 labels from one person give a wide interval: enough to reject a bad judge, not to rank two good
  ones.
- Both candidates also wrote some of the answers they read.
- "Correct" means supported by the articles shown. A right statement based on an article the answer
  did not cite counts as unsupported.
