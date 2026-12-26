# truthtable

**[See the live report: can you trust AI with your company's numbers?](https://diazsk.github.io/truthtable/)**

AI agents now answer business questions by writing SQL against a warehouse, and a wrong answer sounds just as sure as a
right one. truthtable builds a 19.4-million-row Medicare warehouse, asks agents 60 questions with known answers, and
works out why each wrong answer is wrong.

| | |
|---|---|
| **Pipeline** | 6.3 GB of CMS files to a tested model in about 45 seconds on a MacBook Air (M4, 16 GB). DuckDB and dbt, no server |
| **Data quality** | 46 dbt tests, enforced contracts, and 7 kinds of bad data that must stop the build, rechecked on every push |
| **Evaluation** | 4 agents, 1,960 graded answers, all [published](answers) |
| **Finding** | 650 words of notes about the data took an 8B model on a gaming laptop from 60% to 77% |

```mermaid
flowchart LR
  A["CMS files<br/>2023 + 2024, 6.3 GB"] --> B["Raw layer<br/>19.4M rows"]
  B --> C["2023 star schema<br/>never refreshed, on purpose"]
  B --> D["dbt marts<br/>both years, tested"]
  B --> E{{"60 questions<br/>every answer computed two ways"}}
  C --> E
  D --> E
  B & C --> F["AI agents<br/>4 tools, read-only sandbox"]
  F --> G["Score the results,<br/>label each failure"]
  E --> G --> H["Report"]
```

## What the agents got right

60 questions, two wordings each, one run per agent. "Notes" adds about 650 words of documentation to the table definitions.

| Agent | Tables only | With notes | Range if disputed calls go the other way |
|---|---|---|---|
| Claude Code (Sonnet) | 97% | 97% | 93–99%, 88–100% |
| gpt-oss 20B | 74% | 80% | 74–76%, 79–83% |
| Qwen3 8B | 60% | 77% | 60%, 75–77% |
| Granite 4.1 8B | 29% | 45% | 29%, 44–47% |

- **Notes fixed what the models didn't know.** Answers from the wrong year fell from 19 to 0 across the four agents.
- **They didn't fix what the models didn't apply.** Wrong filters rose from 36 to 47. Many of those count territories as
  states, which the notes warn about.
- **Rewording a question changes the result.** For the three local models, 8 to 14 of the 60 questions passed in one wording and failed in the other.

The low end of the range drops 17 accepted answers that got their second check only after the runs. The high end accepts answers that stated
or applied another fair reading, such as a wider definition of "cardiologist". The order of the agents is the same at both ends.

### Do better tables beat better notes?

The three local models took the test again on the [dbt marts](#the-data-pipeline), without the notes. One run each.

| Agent | Original tables | Original tables, with notes | dbt marts, no notes | dbt marts, if both-year totals count |
|---|---|---|---|---|
| gpt-oss 20B | 74% | 80% | 81% | 86% |
| Qwen3 8B | 60% | 77% | 69% | 74% |
| Granite 4.1 8B | 29% | 45% | 42% | 44% |

**The marts did about as well as the notes, and this test can't tell the two apart:** 230 of 360 right against 242. Against the original tables, only Granite's gain is
clearly more than chance under the main grading. In the last column, 13 questions that name no year also accept a total over 2023 and 2024.
Read that way, all three models gain, and the notes column rises by 2 points at most.

- **What the marts fixed:** answers from the wrong year fell from 19 to 4, and wrong formulas such as summed averages from 35 to 19.
- **What they broke:** the per-year tables were joined without the year in 6 wrong answers, and 4 of those came out about double. In 14 more,
  the model filtered on `'Rural'`, `'Facility'` or `'No'` when the value is lower case, found nothing, and usually reported zero.
- **Read this with care:** the marts were designed after seeing these models fail, so this shows that fixing known problems helps, not that any
  tidy model would. Claude Code wasn't run on them.

### Know this before you trust the ranking

- **Claude is on both sides.** This project was built with Claude Code. Claude drafted the questions, the gold SQL and the
  failure labels, and graded the answers to the 8 unanswerable questions, its own included. Everything else is scored by
  comparing results, without a model.
- **17 of the 77 accepted answers were double-checked late.** Every one now agrees with a second query on a separately built
  model. Most of the 17 are the same SQL for 2024, added after Claude Code answered undated questions for 2024, and Claude
  gets most of the credit from them.
- **The notes were written after seeing Qwen3's first failures,** and they address some of them directly.
- **Agreement checks arithmetic, not meaning.** Both queries read the same CMS file, which leaves out any service a provider
  gave to fewer than 11 patients. Answers describe that file, not all of Medicare.

## The data pipeline

[build_warehouse.py](suites/medicare/build_warehouse.py) loads the two CMS files, typed, into a raw layer. [dbt/](dbt) turns
that into four tables people and agents can use. The older 2023 star schema stays, stale on purpose, because real
warehouses have one and the study tests whether agents notice.

| Table | One row per | Rows |
|---|---|---|
| `fct_services` | provider, procedure code, place of service, year | 19,441,503 |
| `dim_providers` | provider, year | 2,382,614 |
| `dim_procedures` | procedure code, year | 12,876 |
| `dim_locations` | location code | 61 |

**Decisions, and the data behind them**

- **Dimensions have a row per year.** Between 2023 and 2024, 18,326 providers moved state, 6,821 changed specialty, and 20
  codes changed whether they count as a drug. One row per provider would rewrite 2023 with 2024's facts. The cost: a join that
  forgets the year doubles the money, and [agents did forget it](#do-better-tables-beat-better-notes).
- **The wrong sum isn't available.** The source has per-service averages, and adding those up is off by 205 times for the
  most common office visit. The marts hold only totals. The one count that can't be added is named `patients_in_row`.
- **`state` holds states.** Territories, armed forces and unknown addresses are in `other_location`.
- **Whole years load, and reload only when asked.** CMS publishes a year at a time and sometimes republishes one. The fact table
  is incremental by year, and `--vars '{reload_year: 2024}'` replaces one. If a source year changes under it, a test fails.
- **The marts have an acceptance test.** All 77 accepted answers are [written again against them](suites/medicare/modeled.yaml)
  and must match the raw layer, so the model is known to answer every question in the suite.

**What went wrong**

- **A type cast changed the data, and two matching queries didn't notice.** Service counts can be fractional (592.1 units of
  a drug), and the first version stored them as integers: cut off in 2023, rounded in 2024, on 18,005 rows. It lost
  $52,552 of $93.7 billion. Both gold queries read the same column, so they agreed. The loader now keeps fractions, and a
  test compares its totals with the CSV. After the fix, all 1,600 answers were graded again and no grade changed.
- **`first()` in Spark kept an arbitrary value.** 522 providers are listed as both participating and not participating in
  Medicare in 2023, and the old pipeline kept whichever row arrived first. The dbt model says `mixed`.
- **It didn't need Spark.** The star schema came from a [PySpark and Delta Lake pipeline](https://github.com/DiazSk/medicare-reimbursement-gap-analyzer).
  Rewritten as [one SQL file](suites/medicare/mart_2023.sql), it has the same 9,660,252 fact rows. Rounding moves
  4,033 of them by a cent or less, and 202 providers' participation differs, for the reason above. A run needs no Java, and no second repository.
- **A table called `providers` broke its own queries.** `COUNT(*) AS providers` then refers to the table. The acceptance test caught it.

The [dbt documentation](https://diazsk.github.io/truthtable/dbt/) has the lineage graph and every column's description.

## Quickstart

Needs [uv](https://docs.astral.sh/uv/). It installs Python 3.12 if you don't have it.

```bash
git clone https://github.com/DiazSk/truthtable.git && cd truthtable
uv run pytest -q                      # no data or model needed
dbt/check_pipeline.sh /tmp/pipeline   # the whole pipeline on made-up data, then seven ways to break it
```

### First report card: NYC taxi

Two months of trips (110 MB, downloaded by the build script), 12 questions, 24 items. This uses Claude
Code on your own plan; any agent below works too.

```bash
uv run suites/nyc_taxi/build_warehouse.py
uv run python -m truthtable.suite suites/nyc_taxi/questions.yaml taxi.duckdb   # every gold pair must agree
uv run python -m truthtable.run suites/nyc_taxi/questions.yaml taxi.duckdb results/nyc_taxi/haiku.jsonl \
  --model claude-code-haiku --cmd "python -m truthtable.claude_code --model haiku"
uv run python -m truthtable.report suites/nyc_taxi/questions.yaml taxi.duckdb report.html results/nyc_taxi/haiku.jsonl
```

Unanswerable questions show as ungraded until you grade them: write a CSV with
`id,phrasing,run,pass,label,secondary,note` and pass it to `truthtable.rescore` ([docs](docs/running-agents.md)).

### Build the Medicare warehouse

Needs about 10 GB of disk.

```bash
curl -LO https://data.cms.gov/sites/default/files/2025-04/e3f823f8-db5b-4cc7-ba04-e7ae92b99757/MUP_PHY_R25_P05_V20_D23_Prov_Svc.csv   # 3.06 GB
curl -LO https://data.cms.gov/sites/default/files/2026-05/b5ebab5a-f490-418a-9bce-4b9f31419356/PHY_R26_P05_V10_D24_Prov_Svc.csv   # 3.25 GB
uv run suites/medicare/build_warehouse.py MUP_PHY_R25_P05_V20_D23_Prov_Svc.csv PHY_R26_P05_V10_D24_Prov_Svc.csv
(cd dbt && uv run --group dbt dbt build)
uv run python -m truthtable.suite suites/medicare/questions.yaml medicare.duckdb                      # two queries per answer must agree
uv run python -m truthtable.suite suites/medicare/questions.yaml medicare.duckdb suites/medicare/modeled.yaml medicare_modeled.duckdb   # and so must the marts
```

### Check the results yourself

[answers/](answers) has all 1,600 answers behind these numbers, repeat runs included: the question, the
agent's SQL and written answer, and the grade. Provider IDs and company names are masked, and the step-by-step transcripts
are left out. With the warehouse built, this grades one file again from scratch:

```bash
mkdir -p results && cp answers/qwen3-8b-16k_c2.jsonl results/check.jsonl   # rescoring edits the file in place
uv run python -m truthtable.rescore suites/medicare/questions.yaml medicare.duckdb results/check.jsonl labels/qwen3-8b-16k_c2.csv
```

The runs on the dbt marts are in [answers/modeled/](answers/modeled). To grade those, use `medicare_modeled.duckdb` and add `--gold-db medicare.duckdb`.

And this rebuilds the live report, the same file every time:

```bash
uv run python -m truthtable.report suites/medicare/questions.yaml medicare.duckdb results/report.html answers/*.jsonl --labels labels --story suites/medicare/story.yaml
```

## More

- [Running agents](docs/running-agents.md): local models, hosted APIs, Claude Code, your own agent, your own data
- [Scoring](docs/scoring.md): how answers are compared, the failure codes, and how good the automatic labels are
  (82.7% agreement on questions the rules had never seen)
- Next: the marts and the notes together, and a view with one row per provider for agents that forget the year.

## Data

CMS [Medicare Physician & Other Practitioners - by Provider and Service](https://data.cms.gov/provider-summary-by-type-of-service/medicare-physician-other-practitioners/medicare-physician-other-practitioners-by-provider-and-service),
public data. CMS data is a work of the U.S. federal government and in the public domain; this project
is independent and not affiliated with or endorsed by CMS. The MIT license covers this repository's
code and documents, not the dataset or the report's typeface, Archivo (SIL Open Font License, see
[ARCHIVO-OFL.txt](src/truthtable/ARCHIVO-OFL.txt)). No question names a provider.
