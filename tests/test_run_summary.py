import json
import sys

from truthtable import run


def test_summary_includes_resumed_answers_for_this_model_and_context(tmp_path, monkeypatch, capsys):
    out = tmp_path / "results.jsonl"
    prior = {"id": "q", "phrasing": 0, "run": 1, "model": "demo", "context": "c0", "pass": True}
    rows = [prior, {**prior, "model": "other"}, {**prior, "context": "c1"},
            {**prior, "id": "earlier", "pass": False}, {**prior, "id": "pending", "pass": None}]
    out.write_text("".join(json.dumps(row) + "\n" for row in rows))
    monkeypatch.setattr(sys, "argv", ["run", "suite", "db", str(out), "--model", "demo", "--cmd", "stub"])
    monkeypatch.setattr(run, "load", lambda path: [{"id": "q", "question": ["first", "second"], "type": "unanswerable"}])
    monkeypatch.setattr(run, "connect", lambda path: None)
    monkeypatch.setattr(run, "schema_ddl", lambda con: "")
    monkeypatch.setattr(run, "run_cmd", lambda *args: dict(sql="", answer_text="Unknown", steps=1, messages=[]))

    run.main()
    assert capsys.readouterr().out.splitlines()[-1] == "1/4 right, 2 to grade by hand"
    run.main()
    assert capsys.readouterr().out.strip() == "1/4 right, 2 to grade by hand"
    assert len(out.read_text().splitlines()) == 6
