"""Rescore a results file against the current suite and harness rules, without calling the model.

    python -m truthtable.rescore suites/medicare/questions.yaml medicare.duckdb results/x.jsonl [labels/x.csv] [--gold-db DB]

- Replays the loop's final-answer rule over each stored transcript, so runs recorded before a
  loop fix count the way the fixed loop would have ended them.
- Re-runs every submitted SQL against the current gold (picks up accept-set additions).
- Applies hand grades (csv: id,phrasing,run,pass,note[,answer]) to unanswerable items. "answer" is a
  hash of the graded answer (truthtable.run.answer_id): grades written for another answer are ignored.
  Without a grade in the CSV, an earlier hand grade of the same answer is kept.
"""
import argparse
import json
import os

from truthtable.agents import final_answer, sql_in
from truthtable.run import answer_id, read_labels, score
from truthtable.suite import load
from truthtable.warehouse import connect


def replay(r):
    """Cut a stored transcript where the current loop would have stopped. Exact: the loop behaved
    the same up to that reply, so nothing after it could have happened."""
    steps = 0
    for i, m in enumerate(r.get("messages") or []):
        if m.get("role") != "assistant":  # --cmd traces hold tool calls, not chat messages
            continue
        steps += 1
        if not m.get("tool_calls") and (final := final_answer(m)) is not None:
            return {**r, **final, "steps": steps, "messages": r["messages"][:i + 1]}
    return {**r, "sql": sql_in(r["answer_text"])} if r["sql"] == "" else r


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("suite")
    p.add_argument("db", help="the warehouse the agent queried")
    p.add_argument("results")
    p.add_argument("labels", nargs="?")
    p.add_argument("--gold-db", help="where the gold SQL runs, if not in db (runs with --context m0)")
    a = p.parse_args()
    path = a.results
    qs = {q["id"]: q for q in load(a.suite)}
    con = connect(a.db)
    gold_con = connect(a.gold_db) if a.gold_db else con
    grade = read_labels(a.labels) if a.labels else lambda r: None

    with open(path) as f:
        old = [json.loads(line) for line in f]
    new = []
    for o in old:
        r = replay({"phrasing": 0, **o})
        passed, reason, error = score(qs[r["id"]], con, r["sql"], r["answer_text"], gold_con) if r["sql"] is not None \
            else (False, "no answer (E1)", None)
        if passed is None and (g := grade(r)):
            passed, reason = g["pass"] == "true", f"hand grade: {g['note']}"
        elif passed is None and o["pass"] is not None and answer_id(o) == answer_id(r):
            passed, reason = o["pass"], o["reason"]
        new.append({**r, "pass": passed, "reason": reason, "error": error})

    tmp = path + ".tmp"  # write then swap: a crash never leaves a half-written results file
    with open(tmp, "w") as f:
        f.writelines(json.dumps(r, default=str) + "\n" for r in new)
    os.replace(tmp, path)

    for o, n in zip(old, new):
        if o["pass"] != n["pass"] or o["reason"] == "no answer (E1)" != n["reason"]:  # not float-digit noise
            print(f"{n['id']}#{n['phrasing']}: {o['pass']} -> {n['pass']}  {n['reason']}")
    judged = [n for n in new if n["pass"] is not None]
    print(f"{sum(n['pass'] for n in judged)}/{len(new)} pass, {len(new) - len(judged)} ungraded")


if __name__ == "__main__":
    main()
