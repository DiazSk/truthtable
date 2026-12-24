import json

import duckdb
import pytest

from truthtable import agents
from truthtable.warehouse import connect


@pytest.fixture
def con(tmp_path):
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as rw:
        rw.execute("CREATE SCHEMA mart; CREATE TABLE mart.t AS SELECT 42 AS a")
    c = connect(path)
    yield c
    c.close()


def _call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def _script(monkeypatch, replies):
    seen = []

    def fake_chat(base_url, model, messages, api_key):
        seen.append([dict(m) for m in messages])
        return replies.pop(0)

    monkeypatch.setattr(agents, "_chat", fake_chat)
    return seen


def test_tool_results_reach_the_model_and_submit_ends_the_run(con, monkeypatch):
    seen = _script(monkeypatch, [
        {"role": "assistant", "content": ""},                               # empty reply: gets nudged
        _call("run_sql", sql="SELECT a FROM mart.t"),
        _call("run_sql", sql="SELEC broken"),                                # error goes back, not raised
        _call("submit_answer", sql="SELECT a FROM mart.t", answer="It is 42."),
    ])
    res = agents.run_agent(con, "q?", agents.schema_ddl(con), model="m", base_url="u")
    assert res["sql"] == "SELECT a FROM mart.t" and res["answer_text"] == "It is 42." and res["steps"] == 4
    assert "submit_answer" in seen[1][-1]["content"]                     # the nudge
    assert '"rows": [[42]]' in seen[2][-1]["content"]                    # run_sql output
    assert '"error": "ParserException' in seen[3][-1]["content"]          # SQL error shown to the model
    assert "TABLE mart.t (a INTEGER)" in seen[0][0]["content"]            # C0 schema in the system prompt


def test_text_reply_is_the_final_answer(con, monkeypatch):  # q06/q21 refusals were nudged 12x before
    _script(monkeypatch, [{"role": "assistant", "content": "The data has no age column."}])
    res = agents.run_agent(con, "q?", "", model="m", base_url="u")
    assert res == {**res, "sql": "", "answer_text": "The data has no age column.", "steps": 1}


def test_submit_written_as_text_counts():  # what qwen3 actually sent on q02 and q16
    msg = {"content": 'submit_answer {"answer": "It is 42.", "sql": "SELECT 42"} trailing'}
    assert agents.final_answer(msg) == {"sql": "SELECT 42", "answer_text": "It is 42."}
    assert agents.final_answer({"content": "submit_answer {broken"})["sql"] == ""  # unparseable: plain text
    msg = {"content": '{"answer":"35,573 providers.","sql":"SELECT 1"}'}  # gpt-oss on q01
    assert agents.final_answer(msg) == {"sql": "SELECT 1", "answer_text": "35,573 providers."}
    assert agents.final_answer({"content": '{"rows": 3}'})["sql"] == ""  # other JSON stays plain text
    msg = {"content": 'Now the answer.{"answer":"\\$2\\nB","sql":"SELECT \'a\\\\\\\\b\'"}'}  # gpt-oss on q53, q40
    assert agents.final_answer(msg) == {"sql": r"SELECT 'a\\b'", "answer_text": "$2\nB"}
    msg = {"content": '{"answer":"CA.\\n```sql\\nSELECT 1\\n```"}'}  # gpt-oss on q44: SQL inside the answer
    assert agents.final_answer(msg)["sql"] == "SELECT 1"
    msg = {"content": "It is 1,071,520.\n```sql\nSELECT 1\n```\nor finally:\n```SQL\nSELECT COUNT(*) FROM t\n```"}
    assert agents.final_answer(msg)["sql"] == "SELECT COUNT(*) FROM t"  # last sql block in prose (qwen3 on q19)


def test_rescore_replay_cuts_where_the_loop_now_stops():
    from truthtable.rescore import replay
    msgs = [{"role": "system"}, {"role": "user"}, _call("list_tables"), {"role": "tool", "content": "[]"},
            {"role": "assistant", "content": "No age data."}, {"role": "user", "content": "nudge"},
            {"role": "assistant", "content": "No age data."}]
    out = replay({"sql": None, "answer_text": None, "steps": 12, "messages": msgs})
    assert (out["sql"], out["answer_text"], out["steps"], len(out["messages"])) == ("", "No age data.", 2, 5)


def test_never_submitting_is_no_answer(con, monkeypatch):
    _script(monkeypatch, [_call("list_tables")] * 3)
    res = agents.run_agent(con, "q?", "", model="m", base_url="u", max_steps=3)
    assert res["sql"] is None and res["answer_text"] is None and res["steps"] == 3


def test_malformed_tool_call_costs_a_step_but_an_outage_stops_the_run(con, monkeypatch):
    import io
    import urllib.error

    replies = ["error parsing tool call: invalid character '$' in string escape code",  # gpt-oss via Ollama
               {"choices": [{"message": {"role": "assistant", "content": "It is 42."}}]}, "out of memory"]

    def urlopen(req, timeout):
        r = replies.pop(0)
        if isinstance(r, str):
            raise urllib.error.HTTPError("u", 500, "Internal Server Error", {}, io.BytesIO(r.encode()))
        return io.BytesIO(json.dumps(r).encode())
    monkeypatch.setattr(agents.urllib.request, "urlopen", urlopen)
    res = agents.run_agent(con, "q?", "", model="m", base_url="http://u")
    assert (res["answer_text"], res["steps"]) == ("It is 42.", 2)
    assert "not valid JSON" in res["messages"][3]["content"]
    with pytest.raises(RuntimeError, match="out of memory"):
        agents.run_agent(con, "q?", "", model="m", base_url="http://u")


def test_sql_shown_without_a_code_block_is_still_the_receipt():  # what gpt-oss and qwen3 actually wrote
    q = "SELECT a\nFROM t\nLIMIT 1;"
    for text in (f"It is 5.\n\nSQL:\n{q}", f"It is 5.\n\nSQL used:\n{q}", f"5\n<sql>\n{q}\n</sql>", f"5\n$sql\n{q}\n$",
                 "It is 5.\\n\\nSQL: " + q):
        assert agents.sql_in(text) == q, text
    assert agents.sql_in("The SQL query executed successfully: select any provider from the list.") == ""
