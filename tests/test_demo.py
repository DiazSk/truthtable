import yaml

from truthtable.demo.__main__ import HERE, make
from truthtable.share import strip
from truthtable.suite import verify


def test_each_scripted_mistake_gets_the_label_it_was_written_for(tmp_path):
    suite, records = make(tmp_path)
    assert verify(suite.qs.values(), suite.con) == 0
    planned = yaml.safe_load((HERE / "analysts.yaml").read_text(encoding="utf-8"))
    assert len(records) == 52
    for r in records:
        code = planned[r["model"]][r["id"]].get("code")
        assert (r["pass"], r.get("label")) == (code is None, code), r
    page = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "scripts, not AI models" in page

    (tmp_path / "questions.yaml").write_text("mine", encoding="utf-8")
    suite.con.close()
    make(tmp_path)  # running it again keeps your edits
    assert (tmp_path / "questions.yaml").read_text(encoding="utf-8") == "mine"


def test_share_drops_transcripts_and_masks_ids():
    r = {"id": "q", "pass": True, "sql": "SELECT 1", "answer_text": "NPI 1234567890", "messages": ["secret"], "agent_meta": {"usage": 1}}
    out = strip(r, r"\b1\d{9}\b")
    assert out["answer_text"] == "NPI [removed]" and out["pass"] is True and not {"messages", "agent_meta"} & out.keys()
