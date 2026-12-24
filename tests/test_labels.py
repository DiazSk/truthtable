import json
import sys

from truthtable import rescore
from truthtable.run import answer_id, read_labels

R = {"id": "q", "phrasing": 0, "run": 1, "sql": "", "answer_text": "The data can't say."}


def test_a_label_only_applies_to_the_answer_it_was_written_for(tmp_path):
    p = tmp_path / "l.csv"
    p.write_text(f"id,phrasing,run,pass,label,secondary,note,answer\nq,0,1,true,,,fine,{answer_id(R)}\n")
    assert read_labels(p)(R)["pass"] == "true"
    assert read_labels(p)({**R, "answer_text": "About 72%."}) is None
    p.write_text("id,phrasing,run,pass,label,secondary,note\nq,0,1,true,,,fine\n")  # no hash: your own labels
    assert read_labels(p)(R)


def test_rescoring_without_labels_keeps_hand_grades(tmp_path, monkeypatch):
    import duckdb
    duckdb.connect(str(tmp_path / "w.duckdb")).close()
    (tmp_path / "q.yaml").write_text("- {id: q, question: [a, b], difficulty: easy, type: unanswerable, targets: [I2], reason: not in the data}\n")
    out = tmp_path / "r.jsonl"
    out.write_text(json.dumps({**R, "pass": True, "reason": "hand grade: fine", "error": None, "messages": []}) + "\n")
    monkeypatch.setattr(sys, "argv", ["rescore", str(tmp_path / "q.yaml"), str(tmp_path / "w.duckdb"), str(out)])
    rescore.main()
    assert json.loads(out.read_text())["pass"] is True
