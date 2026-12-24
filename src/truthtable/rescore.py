"""Rescore a results file against the current suite and harness rules, without calling the model.

    python -m truthtable.rescore suites/medicare/questions.yaml medicare.duckdb results/x.jsonl [labels/x.csv]

- Replays the loop's final-answer rule over each stored transcript, so runs recorded before a
  loop fix count the way the fixed loop would have ended them.
- Re-runs every submitted SQL against the current gold (picks up accept-set additions).
- Applies hand grades (csv: id,phrasing,run,pass,note) to unanswerable items until the
  rubric judge exists.
"""
import csv
import json
import os
import sys

from truthtable.agents import final_answer, sql_in
from truthtable.run import score
from truthtable.suite import load
from truthtable.warehouse import connect


def replay(r):
    """Cut a stored transcript where the current loop would have stopped. Exact: the loop behaved
    the same up to that reply, so nothing after it could have happened."""
    steps = 0
    for i, m in enumerate(r["messages"]):
        if m.get("role") != "assistant":  # --cmd traces hold tool calls, not chat messages
            continue
        steps += 1
        if not m.get("tool_calls") and (final := final_answer(m)) is not None:
            return {**r, **final, "steps": steps, "messages": r["messages"][:i + 1]}
    return {**r, "sql": sql_in(r["answer_text"])} if r["sql"] == "" else r


def main():
    suite, db, path = sys.argv[1:4]
    qs = {q["id"]: q for q in load(suite)}
    con = connect(db)
    grades = {}
    if len(sys.argv) > 4:
        with open(sys.argv[4]) as f:
            grades = {(g["id"], int(g["phrasing"]), int(g["run"])): g for g in csv.DictReader(f)}

    with open(path) as f:
        old = [json.loads(line) for line in f]
    new = []
    for r in old:
        r = replay({"phrasing": 0, **r})
        passed, reason, error = score(qs[r["id"]], con, r["sql"], r["answer_text"]) if r["sql"] is not None \
            else (False, "no answer (E1)", None)
        g = grades.get((r["id"], r["phrasing"], r["run"]))
        if passed is None and g:
            passed, reason = g["pass"] == "true", f"hand grade: {g['note']}"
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
