import json

import duckdb

from truthtable.classify import Suite
from truthtable.report import build, consistency, label_all, right_answer, wilson

QS = [{"id": "n", "type": "scalar", "question": ["How many?", "Count?"], "gold": ["SELECT COUNT(*) FROM t"], "gold_alt": [None]}]


def rec(run, passed, answer="x", sql="SELECT 1"):
    return {"id": "n", "phrasing": 0, "question": "How many?", "model": "m", "context": "c0", "run": run, "pass": passed,
            "reason": "expected 3, got 1", "error": None, "sql": sql, "answer_text": answer}


def test_wilson_and_consistency():
    lo, hi = wilson(116, 120)
    assert round(lo, 3) == 0.917 and round(hi, 3) == 0.987
    assert wilson(0, 0) == (0.0, 1.0)
    assert consistency([rec(1, True), rec(2, True)]) == (1, 1)
    assert consistency([rec(1, True), rec(2, False)]) == (0, 1)
    assert consistency([rec(1, True)]) == (0, 0)


def test_page_is_safe_labeled_and_redacted(tmp_path):
    con = duckdb.connect()
    con.execute("CREATE TABLE t AS SELECT range AS i FROM range(3)")
    f = tmp_path / "m_c0.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in [rec(1, False, "</script><b>ID 1234567890"), rec(2, True), {**rec(1, None), "phrasing": 1}]))
    suite = Suite(QS, con)
    answers = {"n": right_answer(suite, QS[0])}
    assert answers == {"n": "3"}
    records, n = label_all(suite, [f])
    page = build(QS, records, n, answers, {"redact": r"\b1\d{9}\b", "title": "A < B", "examples": [{"answer": "n/0/m/c0", "asked": "How many?", "said": "Nine <b>", "truth": "Three."}]})
    assert n == 0 and "</script><b>ID" not in page and "\\u003c/script>\\u003cb>ID [removed]" in page and "1234567890" not in page
    assert "A &lt; B" in page and "Nine &lt;b&gt;" in page and "Not graded yet</span>" in page
    (tmp_path / "m_c0.csv").write_text("id,phrasing,run,pass,label,secondary,note\nn,0,1,false,S2,,by hand\n")
    records, n = label_all(suite, [f], tmp_path)
    assert n == 1 and records[0]["label"] == "S2" and "By hand" in build(QS, records, n, answers)


def test_right_answer_lists_ties_and_sorts_what_has_no_order():
    vals = lambda rows: f"SELECT * FROM (VALUES {rows}) t(state, n)"
    suite = Suite([], duckdb.connect())
    top = {"type": "topk", "k": 2, "rank_col": "n"}
    want = "FL, 9\nMI, 5\nPA, 5"  # MI and PA tie for 2nd: either is accepted, so both are shown, and TX isn't
    assert right_answer(suite, top | {"gold": [vals("('FL', 9), ('PA', 5), ('MI', 5), ('TX', 1)")]}) == want
    assert right_answer(suite, top | {"gold": [vals("('FL', 9), ('MI', 5), ('PA', 5), ('TX', 1)")]}) == want
    assert right_answer(suite, {"type": "set", "gold": [vals("('VT', 1), ('ME', 1)")]}) == "ME, 1\nVT, 1"
