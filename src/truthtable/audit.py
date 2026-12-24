"""Have a person check the failure labels: build a page with a random sample, then score what they marked.

    python -m truthtable.audit build suites/medicare/questions.yaml medicare.duckdb audit.html results/*.jsonl \\
        [--labels labels] [--story suites/medicare/story.yaml] [--n 30] [--seed 2026]
    python -m truthtable.audit score human_audit.csv

The page shows each failure with its label and asks whether that is the main reason. The reviewer sees the label
first, so this measures agreement with it, not a blind second opinion. Marks stay in the browser until downloaded.
"""
import argparse
import csv
import json
import random
import re
from collections import Counter
from pathlib import Path

import yaml

from truthtable.classify import Suite
from truthtable.report import CODES, CONTEXTS, agent, label_all, right_answer, wilson
from truthtable.suite import load
from truthtable.warehouse import connect

FIELDS = ["id", "phrasing", "model", "context", "run", "label", "verdict", "right_label", "comment"]


def sample(records, n, seed):
    failed = sorted((r for r in records if r["pass"] is False and r["run"] == 1),
                    key=lambda r: (r["id"], r["phrasing"], r["model"], r["context"]))
    return random.Random(seed).sample(failed, min(n, len(failed)))


def tally(rows):
    """-> (agreed, judged, verdict counts). "unsure" and blank marks are left out of judged."""
    n = Counter(r["verdict"] for r in rows)
    return n["agree"], n["agree"] + n["other"] + n["right"], n


def build(suite, qs, picked, story):
    names, redact = story.get("names", {}), story.get("redact")
    hide = lambda s: re.sub(redact, "[removed]", s) if s and redact else s
    items = [{**{k: r[k] for k in ("id", "phrasing", "model", "context", "run", "label")},
              "who": agent(r["model"], names) + ", " + CONTEXTS.get(r["context"], r["context"]).lower(),
              "asked": r.get("question") or qs[r["id"]]["question"][r["phrasing"]], "said": hide(r["answer_text"]) or "(no answer)",
              "sql": hide(r["sql"]) or "(none)", "note": hide(r["note"]) or "", "right": right_answer(suite, qs[r["id"]]),
              "gold": "\n\n-- also accepted\n".join(g.strip() for g in qs[r["id"]].get("gold", [])) or "None: the data can't answer this."}
             for r in picked]
    data = json.dumps({"items": items, "codes": CODES, "fields": FIELDS}).replace("<", "\\u003c")
    return (Path(__file__).parent / "audit.html").read_text().replace("__DATA__", data)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="do", required=True)
    b = sub.add_parser("build")
    b.add_argument("suite")
    b.add_argument("db")
    b.add_argument("out")
    b.add_argument("results", nargs="+")
    b.add_argument("--labels", metavar="DIR")
    b.add_argument("--story", metavar="YAML")
    b.add_argument("--n", type=int, default=30)
    b.add_argument("--seed", type=int, default=2026)
    sub.add_parser("score").add_argument("csv")
    a = p.parse_args()
    if a.do == "score":
        with open(a.csv) as f:
            k, n, counts = tally(list(csv.DictReader(f)))
        lo, hi = wilson(k, n)
        print(f"agreed with {k} of {n} labels ({k / n:.0%}, 95% interval {lo:.0%} to {hi:.0%}); marks: {dict(counts)}" if n else "nothing marked yet")
        return
    qs = load(a.suite)
    suite = Suite(qs, connect(a.db))
    story = yaml.safe_load(Path(a.story).read_text()) if a.story else {}
    picked = sample(label_all(suite, a.results, a.labels)[0], a.n, a.seed)
    Path(a.out).write_text(build(suite, {q["id"]: q for q in qs}, picked, story))
    print(f"{a.out}: {len(picked)} failures to check")


if __name__ == "__main__":
    main()
