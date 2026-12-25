# Running agents and scoring them

## Use your own data

A suite is two things: a DuckDB file, and a `questions.yaml` like
[suites/nyc_taxi/questions.yaml](../suites/nyc_taxi/questions.yaml). DuckDB can read Parquet, CSV, Postgres,
MySQL and SQLite into that file. Write each correct answer as SQL twice, by two different routes: on the
taxi suite that check caught a wrong answer of ours, caused by a few trips dated 2009.

## Run an agent

With [Ollama](https://ollama.com). Its default 4k context silently drops the start of a
multi-step run, so make the 16k variant once:

```bash
ollama pull qwen3:8b && ollama create qwen3-8b-16k -f models/qwen3-8b-16k.Modelfile
uv run python -m truthtable.run suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b-16k_c0.jsonl \
  --model qwen3-8b-16k --base-url http://localhost:11434/v1
```

Results append to the JSONL with the full transcript, and a rerun skips finished items. For a
hosted API, pass its base URL and `--api-key-env NAME_OF_ENV_VAR`. The model can run on another
machine: point `--base-url` at it. For another local model, change the `FROM` line in the Modelfile.

Add `--context c2` for the "with notes" runs (and write to a different file, such as `results/qwen3-8b-16k_c2.jsonl`).
It adds the files in [suites/medicare/context/](../suites/medicare/context) to what the agent reads first.

## Run Claude Code as the agent

`--cmd` runs any agent that reads `{question, context, db_path}` as JSON on stdin and prints
`{sql, answer_text}` on stdout. The bundled Claude Code wrapper uses your own Claude plan:

```bash
uv run python -m truthtable.run suites/medicare/questions.yaml medicare.duckdb results/claude-code-sonnet_c0.jsonl \
  --model claude-code-sonnet --cmd "python -m truthtable.claude_code --model sonnet"
```

It gets the same system prompt and the same four tools (served over MCP by `truthtable.mcp_server`),
with no built-in tools, other MCP servers, settings, hooks, plugins or CLAUDE.md. Claude Code still
adds its own environment block, including today's date, which the local models don't get.

Rescore later against the current gold and hand grades, without calling the model. The published labels carry a hash of
the answer they describe, so they apply only to our runs. Grade your own unanswerable questions in your own file:

```bash
uv run python -m truthtable.rescore suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b-16k_c0.jsonl labels/qwen3-8b-16k_c0.csv
```

Label the failures and build the report card. Add `--labels DIR` to use hand labels, and
`--story suites/medicare/story.yaml` for the title, featured answers, caveats and redaction of provider IDs:

```bash
uv run python -m truthtable.classify suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b-16k_c0.jsonl
uv run python -m truthtable.report suites/medicare/questions.yaml medicare.duckdb report.html results/*.jsonl
```

To have a person check the labels, build a page with a random 30 of them, mark each one in the browser, then score the download:

```bash
uv run python -m truthtable.audit build suites/medicare/questions.yaml medicare.duckdb audit.html results/*.jsonl
uv run python -m truthtable.audit score human_audit.csv
```

## Test agents on a different model of the same data

The question is whether a better data model helps an agent more than written notes do. Give the agent the dbt marts,
and grade it against the original warehouse:

```bash
uv run python -m truthtable.run suites/medicare/questions.yaml medicare_modeled.duckdb results/qwen3-8b-16k_m0.jsonl \
  --gold-db medicare.duckdb --context m0 --model qwen3-8b-16k --base-url http://localhost:11434/v1
```

`truthtable.rescore` takes the same `--gold-db`.
