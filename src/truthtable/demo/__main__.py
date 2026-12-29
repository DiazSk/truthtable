"""See what truthtable catches, in seconds: no model, API key or download.

    truthtable demo [--no-open]

Builds a small made-up shop in ./truthtable-demo and scores two scripted analysts on it, one careful and one hasty.
The scoring, failure labels and report are the real ones. Then point your own agent at the same files.
"""
import json
import shutil
import sys
import webbrowser
from pathlib import Path

import duckdb
import yaml

from truthtable.classify import Suite, classify
from truthtable.report import CODES, build, label_all, right_answer
from truthtable.run import score
from truthtable.suite import load
from truthtable.warehouse import connect, run_sql

HERE = Path(__file__).parent
STORY = {
    "title": "What would you have believed?",
    "answer": "One analyst is careful. The other sounds just as sure.",
    "intro": "This is the truthtable demo: thirteen questions about a made-up online shop, each asked two ways. "
             "The two analysts are scripts, not AI models, so these scores say nothing about any AI.",
    "names": {"careful-analyst": "Careful analyst", "hasty-analyst": "Hasty analyst"},
    "about": {"careful-analyst": "scripted", "hasty-analyst": "scripted, makes a different classic mistake each time"},
}


def make(out):
    """Write the demo into folder out. -> (suite, records)."""
    out.mkdir(exist_ok=True)
    db = out / "shop.duckdb"
    db.unlink(missing_ok=True)
    with duckdb.connect(str(db)) as con:
        con.execute((HERE / "shop.sql").read_text(encoding="utf-8"))
    if not (out / "questions.yaml").exists():  # yours to edit: a second demo run must not undo that
        shutil.copy(HERE / "questions.yaml", out)
    qs, con = load(HERE / "questions.yaml"), connect(str(db))
    analysts = yaml.safe_load((HERE / "analysts.yaml").read_text(encoding="utf-8"))
    records = []
    for q in qs:
        for name, answers in analysts.items():
            a = answers[q["id"]]
            sql = q["gold"][0] if a.get("gold") else a.get("sql", "")
            # Let score handle invalid SQL when the scripted reply needs no rows.
            says = a["says"]
            if "{r" in says:
                says = says.format(r=run_sql(con, sql)[1])
            passed, reason, error = score(q, con, sql, says)
            records += [{"id": q["id"], "phrasing": ph, "question": text, "model": name, "context": "c0", "run": 1,
                         "pass": a.get("pass", passed), "reason": reason, "error": error, "sql": sql, "answer_text": says, "steps": 1, "seconds": 0}
                        for ph, text in enumerate(q["question"])]
    results = out / "results.jsonl"
    results.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    suite = Suite(qs, con)
    records, n = label_all(suite, [results])
    page = build(qs, records, n, {q["id"]: right_answer(suite, q) for q in qs}, STORY)
    (out / "report.html").write_text(page, encoding="utf-8")
    return suite, records


def main():
    out = Path("truthtable-demo")
    suite, records = make(out)
    for name in dict.fromkeys(r["model"] for r in records):
        mine = [r for r in records if r["model"] == name and r["phrasing"] == 0]
        print(f"\n{name}: {sum(r['pass'] for r in mine)} of {len(mine)} right")
        for r in mine:
            if not r["pass"]:
                truth = right_answer(suite, suite.qs[r["id"]]).replace("\n", "; ")
                print(f"\n  {r['question']}\n    said   {r['answer_text']}\n    truth  {truth}\n    why    {CODES[r['label']][0]} ({r['label']}): {r['note']}")
    page = (out / "report.html").resolve()
    print(f"\nReport: {page}\n\nTest your own agent on the same questions (any OpenAI-style endpoint, or --cmd for anything else):\n"
          f"  truthtable run {out}/questions.yaml {out}/shop.duckdb {out}/mine.jsonl --model qwen3:8b --base-url http://localhost:11434/v1\n"
          f"  truthtable report {out}/questions.yaml {out}/shop.duckdb {out}/mine.html {out}/mine.jsonl")
    if "--no-open" not in sys.argv:
        webbrowser.open(page.as_uri())


if __name__ == "__main__":
    main()
