"""Load a question suite and prove its gold answers.

Every gold SQL must agree with an independent gold_alt where a second route exists: two formulations
that agree are much less likely to share a bug.

    python -m truthtable.suite suites/medicare/questions.yaml medicare.duckdb [suites/medicare/modeled.yaml medicare_modeled.duckdb]

The optional pair is the same answers written for another model of the same data: {question id: [one query per gold]}.
Each must agree too, which proves that model can answer every question.
"""
import sys

import yaml

from truthtable.compare import check
from truthtable.warehouse import connect, run_sql

TYPES = {"scalar", "set", "ordered", "topk", "unanswerable"}


def load(path):
    with open(path, encoding="utf-8") as f:
        qs = yaml.safe_load(f)
    if not isinstance(qs, list):
        raise yaml.YAMLError("expected a list of questions")
    ids = set()
    for i, q in enumerate(qs, 1):
        if not isinstance(q, dict):
            raise yaml.YAMLError(f"question {i}: expected a mapping")
        if "id" not in q:
            raise yaml.YAMLError(f"question {i}: missing 'id'")
        qid = q["id"]
        if not isinstance(qid, (str, int)) or not str(qid).strip():
            raise yaml.YAMLError(f"question {i}: expected a nonempty id")
        if qid in ids:
            raise yaml.YAMLError(f"{qid}: duplicate question id")
        ids.add(qid)
        for key in ("type", "question"):
            if key not in q:
                raise yaml.YAMLError(f"{qid}: missing {key!r}")
        if not isinstance(q["type"], str) or q["type"] not in TYPES:
            raise yaml.YAMLError(f"{qid}: unknown type {q['type']!r}, expected one of {', '.join(sorted(TYPES))}")
        if not isinstance(q["question"], list) or len(q["question"]) < 2:
            raise yaml.YAMLError(f"{qid}: question needs 2+ phrasings")
        if q["type"] == "unanswerable":
            if "gold" in q or not q.get("reason"):
                raise yaml.YAMLError(f"{qid}: unanswerable needs a reason, no gold")
            continue
        gold, alt = q.get("gold"), q.get("gold_alt")
        if not isinstance(gold, list) or not gold:
            raise yaml.YAMLError(f"{qid}: expected a nonempty list of gold queries")
        if not isinstance(alt, list) or len(alt) != len(gold):
            raise yaml.YAMLError(f"{qid}: expected one gold_alt entry per gold query ({len(gold)} total)")
        if q["type"] == "topk" and not {"k", "rank_col"} <= q.keys():
            raise yaml.YAMLError(f"{qid}: topk needs k and rank_col")
    return qs


def verify(qs, con, other=None, other_con=None):
    """Print one line per gold pair; return how many disagree. other: {id: [sql per gold]} to run on other_con instead of gold_alt."""
    bad = 0
    for q in qs:
        if q["type"] == "unanswerable":
            print(f"  -  {q['id']}: unanswerable")
            continue
        alts = q["gold_alt"] if other is None else other.get(q["id"], [])
        if len(alts) != len(q["gold"]):
            print(f"BAD {q['id']}: {len(alts)} queries for {len(q['gold'])} accepted answers")
            bad += 1
            continue
        for i, (g, a) in enumerate(zip(q["gold"], alts)):
            gold = run_sql(con, g)[:2]
            if not gold[1] or gold[1][0][0] is None:  # two empty/NULL answers would "agree"
                ok, why = False, "gold is empty or NULL"
            elif a is None:  # a 2024 twin: no independent path exists, so only sanity-check it
                ok, why = True, "twin, no independent path"
            else:
                alt = run_sql(other_con or con, a)[:2]
                ok, why = check(q["type"], [gold], alt, k=q.get("k"), rank_col=q.get("rank_col"))
            bad += not ok
            print(f"{' ok' if ok else 'BAD'} {q['id']}[{i}]: {why} | {len(gold[1])} rows, first {gold[1][0]}")
    return bad


if __name__ == "__main__":
    qs = load(sys.argv[1])
    con = connect(sys.argv[2])
    if len(sys.argv) > 4:
        with open(sys.argv[3], encoding="utf-8") as f:
            bad = verify(qs, con, yaml.safe_load(f), connect(sys.argv[4]))
    else:
        bad = verify(qs, con)
    print(f"{len(qs)} questions, {bad} disagreeing gold pairs")
    sys.exit(bad > 0)
