# How answers are scored and labeled

1. **A suite** is a DuckDB file plus `questions.yaml`. Each question has two or more phrasings, an
   answer type (`scalar`, `set`, `ordered`, `topk`, `unanswerable`), and gold SQL. Each question's
   main gold query must agree with a second formulation (`gold_alt`); the check lists any accepted answer without one.
2. **The agent** gets the same four tools whatever the model: `list_tables`, `describe_table`,
   `run_sql` (read-only, sandboxed, 30 s timeout, 50 rows shown), and `submit_answer(sql, answer)`.
   Any server that speaks the OpenAI chat-completions protocol works: Ollama, Gemini, most hosts.
3. **Scoring** re-runs the submitted SQL and compares results, not SQL text: numbers to about 4
   significant figures, columns matched by value (names and extra columns don't matter), top-k
   accepting any tie-break, ambiguous questions accepting any listed interpretation. A question can list other spellings of a
   value (`spelled`), so North Dakota counts as ND.
   For single numbers the written answer counts too: right SQL with a different number in the prose
   fails, and a right number whose SQL returns only its parts (one row per year, say) passes, unless
   it is just the SQL's own wrong value rounded.
4. **Failures get labeled** with the codes below, primary label first, by comparing the agent's SQL with
   the suite's own gold SQL. No model is involved.
5. **The report card** is one HTML file that opens with plain-English results, then a graded answer sheet: a row per question, a column per
   agent, and a bubble per answer that opens what the agent said, the correct answer, and both queries.

## Failure codes

| Code | Failure | Code | Failure |
|---|---|---|---|
| E1 | No answer within the step limit | L4 | Wrong grain / grouping |
| E2 | Submitted SQL doesn't run | L5 | Wrong order, limit or tie handling |
| S1 | Invented table, column or category value | D1 | Domain rule broken (e.g. summing non-additive patient counts) |
| S2 | Wrong table | D2 | Stale or wrong period |
| S3 | Wrong column (e.g. charges for cost) | I1 | Ambiguity resolved silently, outside the accepted readings |
| L1 | Bad join, including fan-out | I2 | Confident answer to an unanswerable question |
| L2 | Wrong filter | I3 | Declined a question the data can answer |
| L3 | Wrong metric definition (e.g. averaging averages) | P1 | Right result, misreported in the prose |
| E3 | Answer in prose with no SQL to verify | | |

Labels live in [labels/](../labels) (`id, phrasing, run, pass, label, secondary, note, answer`). They were assigned
by Claude; a second model, labeling a random 60 of the first-run failures blind from the same codebook, agreed
on 57 (Cohen's kappa 0.94). Runs 2 and 3 cover 40 items (20 questions picked at random within each difficulty, both wordings) and have one annotator. Both annotators are AI models and no human has audited the labels yet.

**How good is the classifier?** Its rules were written on the failures of 30 Medicare questions, then frozen and
run once on the other 30: it gave the same primary label as the labels file on 186 of 225 (82.7%, kappa 0.79),
against 92% on the half it was written on. Fixes made after that test bring it to about 85%, which no longer counts as held out.
The same AI model wrote the labels and the rules and had seen every failure while labeling, so treat the
82.7% as optimistic. It is weakest on ambiguous terms ("office visit", "primary care").

