"""Run one agent over a suite and score every answer into a resumable JSONL file.

    python -m truthtable.run suites/medicare/questions.yaml medicare.duckdb results/qwen3-8b_c0.jsonl \\
        --model qwen3-8b-16k --base-url http://localhost:11434/v1

Ollama serves a 4k context by default, which a multi-step run overflows silently (the schema
falls off the front). Make the 16k variant once:
    ollama create qwen3-8b-16k -f models/qwen3-8b-16k.Modelfile

Every phrasing of every question is its own item. Rerunning skips (question, phrasing, model,
context, run) rows already in the file, so a crash or a closed laptop costs only the item in
flight. Errors talking to the model stop the run instead of being recorded: an outage is not an
agent failure.
"""
import argparse
import csv
import functools
import hashlib
import json
import os
import shlex
import subprocess
import time

from truthtable.agents import run_agent, schema_ddl
from truthtable.compare import check, check_prose, names_answer
from truthtable.suite import load
from truthtable.warehouse import connect, run_sql


@functools.lru_cache(maxsize=None)
def _gold(con, sql):
    return run_sql(con, sql)[:2]


def score(q, con, sql, answer, gold_con=None):
    """Result score, then the written answer for scalars. Returns (passed, reason, error).
    gold_con: where the gold SQL runs, when the agent worked on a different model of the same data."""
    if q["type"] == "unanswerable":
        return None, "rubric", None
    if not sql:
        return False, "no SQL submitted", None
    try:
        got = run_sql(con, sql, max_rows=100_000)[:2]  # far above any gold; a runaway result fails on row count, not memory
    except Exception as e:
        return False, "final SQL failed", f"{type(e).__name__}: {e}"
    if spelled := {k.casefold(): v for k, v in q.get("spelled", {}).items()}:
        got = got[0], [tuple(spelled.get(v.strip().casefold(), v) if isinstance(v, str) else v for v in row) for row in got[1]]
    golds = [_gold(gold_con or con, g) for g in q["gold"]]
    ok, why = check(q["type"], golds, got, k=q.get("k"), rank_col=q.get("rank_col"), unit=q.get("unit"))
    if q["type"] == "scalar" and answer:
        said = check_prose(golds, got, answer, q.get("unit"), " ".join(q["question"]))
        if ok and said is False:
            return False, "right SQL, but the written answer gives a different number", None
        if not ok and said and got[1]:
            return True, "ok (written answer; the SQL returns its parts)", None
        if ok and q.get("says") and not names_answer(q["says"], answer):
            return False, "right SQL, but the written answer doesn't name it", None
    return ok, why, None


def answer_id(r):
    """Short hash of what the agent submitted, so a hand label only ever applies to the answer it was written for."""
    return hashlib.sha1(f"{r['sql']}\n{r['answer_text']}".encode()).hexdigest()[:10]


def read_labels(path):
    """-> lookup(record): its row in a labels CSV, or None. Rows with an "answer" hash must match the record's answer."""
    with open(path, encoding="utf-8") as f:
        rows = {(g["id"], int(g["phrasing"]), int(g["run"])): g for g in csv.DictReader(f)}

    def lookup(r):
        g = rows.get((r["id"], r["phrasing"], r["run"]))
        return g if g and g.get("answer") in (None, "", answer_id(r)) else None
    return lookup


def run_cmd(cmd, question, context, db):
    """The --cmd contract: {question, context, db_path} as JSON on stdin; {sql, answer_text, steps, trace}
    as JSON on stdout. sql None means no answer (E1). A non-zero exit stops the run (an outage, not a failure)."""
    p = subprocess.run(shlex.split(cmd), input=json.dumps({"question": question, "context": context, "db_path": db}),
                       capture_output=True, encoding="utf-8", timeout=1800)
    if p.returncode:
        raise RuntimeError(f"agent command failed ({p.returncode}): {p.stderr.strip()[-500:]}")
    out = json.loads(p.stdout)
    return {"sql": out.get("sql"), "answer_text": out.get("answer_text"), "steps": out.get("steps") or 0,
            "messages": out.get("trace", []), "agent_meta": out.get("meta")}


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("suite")
    p.add_argument("db")
    p.add_argument("out")
    p.add_argument("--model", required=True, help="model name; with --cmd, the label recorded in results")
    p.add_argument("--base-url", help="OpenAI-protocol endpoint for the built-in loop")
    p.add_argument("--cmd", help="run this agent command instead of the built-in loop (see run_cmd)")
    p.add_argument("--api-key-env", help="name of the env var holding the API key (keys never go on the command line)")
    p.add_argument("--runs", type=int, default=1)
    p.add_argument("--only", nargs="*", help="question ids to run")
    p.add_argument("--context", choices=["c0", "c1", "c2", "m0"], default="c0",
                   help="c0 schema only; c1 + column dictionary; c2 + data-team notes (files in <suite dir>/context/); "
                        "m0 schema only, on a remodeled warehouse (needs --gold-db)")
    p.add_argument("--gold-db", help="run the gold SQL here instead of in db: for testing agents on another model of the same data")
    a = p.parse_args()
    if not (a.base_url or a.cmd):
        p.error("give --base-url (built-in loop) or --cmd (external agent)")
    if (a.context == "m0") != bool(a.gold_db):
        p.error("--context m0 and --gold-db go together: results from different warehouses must not share a label")

    qs = [q for q in load(a.suite) if not a.only or q["id"] in a.only]
    con = connect(a.db)
    gold_con = connect(a.gold_db) if a.gold_db else con
    ctx_name = a.context
    docs = {"c0": [], "c1": ["c1_dictionary.md"], "c2": ["c1_dictionary.md", "c2_glossary.md"], "m0": []}[ctx_name]
    context = "\n\n".join([schema_ddl(con)] + [open(os.path.join(os.path.dirname(a.suite), "context", d), encoding="utf-8").read()
                                                 for d in docs])
    api_key = os.environ[a.api_key_env] if a.api_key_env else None

    counts = {True: 0, False: 0, None: 0}
    done = set()
    if os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            for r in map(json.loads, f):
                if r["model"] == a.model and r["context"] == ctx_name:
                    done.add((r["id"], r.get("phrasing", 0), r["run"]))
                    counts[r["pass"]] += 1
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)

    with open(a.out, "a", encoding="utf-8") as f:
        for run in range(1, a.runs + 1):
            for q, (ph, question) in ((q, x) for q in qs for x in enumerate(q["question"])):
                if (q["id"], ph, run) in done:
                    continue
                t = time.monotonic()
                res = run_cmd(a.cmd, question, context, a.db) if a.cmd else \
                    run_agent(con, question, context, model=a.model, base_url=a.base_url, api_key=api_key)
                seconds = round(time.monotonic() - t, 1)
                passed, reason, error = score(q, con, res["sql"], res["answer_text"], gold_con) if res["sql"] is not None \
                    else (False, "no answer (E1)", None)
                f.write(json.dumps({"id": q["id"], "phrasing": ph, "question": question, "model": a.model, "context": ctx_name, "run": run,
                                    "pass": passed, "reason": reason, "error": error, "sql": res["sql"],
                                    "answer_text": res["answer_text"], "steps": res["steps"], "seconds": seconds,
                                    "messages": res["messages"], "agent_meta": res.get("agent_meta")},
                                   default=str) + "\n")
                f.flush()
                counts[passed] += 1
                mark = {True: "PASS", False: "FAIL", None: "JUDGE"}[passed]
                print(f"{mark:5} {q['id']:32}#{ph} {seconds:6.1f}s {res['steps']:2} steps  {reason}", flush=True)

    print(f"{counts[True]}/{sum(counts.values())} right, {counts[None]} to grade by hand")


if __name__ == "__main__":
    main()
