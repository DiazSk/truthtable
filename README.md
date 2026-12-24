# truthtable

**[See the live report: can you trust AI with your company's numbers?](https://diazsk.github.io/truthtable/)**

Test AI data agents (LLMs that answer business questions by querying a warehouse) against
questions with known answers, and sort every failure by root cause: wrong table, bad filter,
wrong metric, stale data, invented column, confident answer to an unanswerable question.

**Status: early.** The harness runs end to end on a 19M-row Medicare warehouse with Claude Code and
three local models, labels failures by rule, and writes an HTML report card. A second, smaller suite on
NYC taxi trips needs only a 110 MB download.

**Claude is on both sides of the Medicare test.** This project was built with Claude Code, and Claude drafted the
questions, the gold SQL and the failure labels. Claude Code is also one of the agents tested, and it scored
highest. Every gold query must agree with a second one written differently, and scoring compares results without
a model, except for unanswerable questions, which Claude graded from a rubric. That doesn't rule out a home
advantage, so the questions, gold SQL and labels are all here to check.

## How it works

1. **A suite** is a DuckDB file plus `questions.yaml`. Each question has two or more phrasings, an
   answer type (`scalar`, `set`, `ordered`, `topk`, `unanswerable`), and gold SQL. Every gold
   query must agree with an independent second formulation (`gold_alt`) before it counts.
2. **The agent** gets the same four tools whatever the model: `list_tables`, `describe_table`,
   `run_sql` (read-only, sandboxed, 30 s timeout, 50 rows shown), and `submit_answer(sql, answer)`.
   Any server that speaks the OpenAI chat-completions protocol works: Ollama, Gemini, most hosts.
3. **Scoring** re-runs the submitted SQL and compares results, not SQL text: numbers to about 4
   significant figures, columns matched by value (names and extra columns don't matter), top-k
   accepting any tie-break, ambiguous questions accepting any listed interpretation.
   For single numbers the written answer counts too: right SQL with a different number in the prose
   fails, and a right number whose SQL returns only its parts (one row per year, say) passes, unless
   it is just the SQL's own wrong value rounded.
4. **Failures get labeled** with the codes below, primary label first, by comparing the agent's SQL with
   the suite's own gold SQL. No model is involved.
5. **The report card** is one HTML file that opens with plain-English results, then a graded answer sheet: a row per question, a column per
   agent, and a bubble per answer that opens what the agent said, the correct answer, and both queries.

## Quickstart

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
git clone https://github.com/DiazSk/truthtable.git && cd truthtable
uv sync
uv run pytest -q                      # no data or model needed
```

### First report card: NYC taxi

Two months of trips (110 MB, downloaded by the build script), 12 questions, 24 items. This uses Claude
Code on your own plan; any agent below works too.

```bash
uv run suites/nyc_taxi/build_warehouse.py
uv run python -m truthtable.suite suites/nyc_taxi/questions.yaml taxi.duckdb   # every gold pair must agree
uv run python -m truthtable.run suites/nyc_taxi/questions.yaml taxi.duckdb results/taxi_haiku.jsonl \
  --model claude-code-haiku --cmd "python -m truthtable.claude_code --model haiku"
uv run python -m truthtable.report suites/nyc_taxi/questions.yaml taxi.duckdb report.html results/taxi_haiku.jsonl
```

Unanswerable questions show as ungraded until you grade them: write a CSV with
`id,phrasing,run,pass,label,secondary,note` and pass it to `truthtable.rescore` (below).

### Use your own data

A suite is two things: a DuckDB file, and a `questions.yaml` like
[suites/nyc_taxi/questions.yaml](suites/nyc_taxi/questions.yaml). DuckDB can read Parquet, CSV, Postgres,
MySQL and SQLite into that file. Write each correct answer as SQL twice, by two different routes: on the
taxi suite that check caught a wrong answer of ours, caused by a few trips dated 2009.

### Build the Medicare warehouse

The 2023 star schema comes from
[medicare-reimbursement-gap-analyzer](https://github.com/DiazSk/medicare-reimbursement-gap-analyzer):
run its local pipeline first (about 4 minutes, needs Java). The 2024 raw rows come straight from CMS.

```bash
curl -LO https://data.cms.gov/sites/default/files/2026-05/b5ebab5a-f490-418a-9bce-4b9f31419356/PHY_R26_P05_V10_D24_Prov_Svc.csv   # 3.25 GB
uv run suites/medicare/build_warehouse.py ../medicare-reimbursement-gap-analyzer/data PHY_R26_P05_V10_D24_Prov_Svc.csv
uv run python -m truthtable.suite suites/medicare/questions.yaml medicare.duckdb   # every gold pair must agree
```

The warehouse has a raw layer (`cms.*`, 2023 and 2024), a modeled star schema (`mart.*`, 2023
only, so it goes stale), and one leftover analyst table (`scratch.*`) that ranks by the wrong metric.

### Run an agent

With [Ollama](https://ollama.com). Its default 4k context silently drops the start of a
multi-step run, so make the 16k variant once:

```bash
ollama pull qwen3:8b && ollama create qwen3-8b-16k -f models/qwen3-8b-16k.Modelfile
uv run python -m truthtable.run suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b-16k_c0.jsonl \
  --model qwen3-8b-16k --base-url http://localhost:11434/v1
```

Results append to the JSONL with the full transcript, and a rerun skips finished items. For a
hosted API, pass its base URL and `--api-key-env NAME_OF_ENV_VAR`. The model can run on another
machine: point `--base-url` at it.

### Run Claude Code as the agent

`--cmd` runs any agent that reads `{question, context, db_path}` as JSON on stdin and prints
`{sql, answer_text}` on stdout. The bundled Claude Code wrapper uses your own Claude plan:

```bash
uv run python -m truthtable.run suites/medicare/questions.yaml medicare.duckdb results/claude-code-sonnet_c0.jsonl \
  --model claude-code-sonnet --cmd "python -m truthtable.claude_code --model sonnet"
```

It gets the same system prompt and the same four tools (served over MCP by `truthtable.mcp_server`),
with no built-in tools, other MCP servers, settings, hooks, plugins or CLAUDE.md. Claude Code still
adds its own environment block, including today's date, which the local models don't get.

Rescore later against the current gold and hand grades, without calling the model:

```bash
uv run python -m truthtable.rescore suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b-16k_c0.jsonl labels/qwen3-8b-16k_c0.csv
```

Label the failures and build the report card. Add `--labels labels` to use the published labels, and
`--story suites/medicare/story.yaml` for the title, featured answers, caveats and redaction of provider IDs:

```bash
uv run python -m truthtable.classify suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b-16k_c0.jsonl
uv run python -m truthtable.report suites/medicare/questions.yaml medicare.duckdb report.html results/*.jsonl
```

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

Labels live in `labels/*.csv` (`id, phrasing, run, pass, label, secondary, note`). They were assigned
by Claude; a second model, labeling a random 60 of the first-run failures blind from the same codebook, agreed
on 57 (Cohen's kappa 0.94). Runs 2 and 3 cover a random 40-item subset and have one annotator. Both annotators are AI models and no human has audited the labels yet.

**How good is the classifier?** Its rules were written on the failures of 30 Medicare questions, then frozen and
run once on the other 30: it gave the same primary label as the labels file on 186 of 225 (82.7%, kappa 0.79),
against 92% on the half it was written on. Fixes made after that test bring it to 191 of 225 (84.9%), which no longer counts as held out.
The same AI model wrote the labels and the rules and had seen every failure while labeling, so treat the
82.7% as optimistic. It is weakest on ambiguous terms ("office visit", "primary care").

## Data

CMS [Medicare Physician & Other Practitioners - by Provider and Service](https://data.cms.gov/provider-summary-by-type-of-service/medicare-physician-other-practitioners/medicare-physician-other-practitioners-by-provider-and-service),
public data. CMS data is a work of the U.S. federal government and in the public domain; this project
is independent and not affiliated with or endorsed by CMS. The MIT license covers this repository's
code and documents, not the dataset or the report's typeface, Archivo (SIL Open Font License, see
[ARCHIVO-OFL.txt](src/truthtable/ARCHIVO-OFL.txt)). Questions stay at the aggregate level; none single out a provider.
