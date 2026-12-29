import json
import pathlib
import shlex
import sys

import duckdb
import pytest

from truthtable.mcp_server import handle
from truthtable import run as run_module
from truthtable.run import run_cmd, score
from truthtable.suite import load, verify
from truthtable.warehouse import connect

ECHO = "import json,sys; d=json.load(sys.stdin); print(json.dumps({'sql':'SELECT 1','answer_text':d['question'],'steps':2}))"


def test_cmd_contract_round_trip():
    res = run_cmd(f"{shlex.quote(sys.executable)} -c {shlex.quote(ECHO)}", "q?", "ctx", "w.duckdb")
    assert (res["sql"], res["answer_text"], res["steps"], res["messages"]) == ("SELECT 1", "q?", 2, [])


def test_failing_agent_command_stops_the_run():
    with pytest.raises(RuntimeError):
        run_cmd(f"{shlex.quote(sys.executable)} -c 'raise SystemExit(3)'", "q?", "", "w.duckdb")


def test_mcp_server_lists_tools_runs_sql_and_records_submission(tmp_path):
    path, trace = str(tmp_path / "w.duckdb"), str(tmp_path / "trace.jsonl")
    with duckdb.connect(path) as rw:
        rw.execute("CREATE TABLE t AS SELECT 7 AS a")
    con = connect(path)
    names = [t["name"] for t in handle(con, trace, {"id": 1, "method": "tools/list"})["result"]["tools"]]
    assert names == ["list_tables", "describe_table", "run_sql", "submit_answer"]
    out = handle(con, trace, {"id": 2, "method": "tools/call", "params": {"name": "run_sql", "arguments": {"sql": "SELECT a FROM t"}}})
    assert '"rows": [[7]]' in out["result"]["content"][0]["text"]
    handle(con, trace, {"id": 3, "method": "tools/call", "params": {"name": "submit_answer", "arguments": {"sql": "SELECT a FROM t", "answer": "7"}}})
    assert [json.loads(l)["tool"] for l in open(trace)] == ["run_sql", "submit_answer"]
    assert handle(con, trace, {"method": "notifications/initialized"}) is None


def test_an_agent_on_a_remodeled_warehouse_is_graded_against_the_original():
    raw, model = duckdb.connect(), duckdb.connect()
    raw.execute("CREATE TABLE sales AS SELECT 2 AS qty, 5.0 AS price")
    model.execute("CREATE TABLE revenue AS SELECT 10.0 AS total")
    q = {"id": "r", "type": "scalar", "question": ["Revenue?"] * 2, "gold": ["SELECT SUM(qty * price) FROM sales"]}
    assert score(q, model, "SELECT total FROM revenue", "10", raw) == (True, "ok", None)
    assert score(q, model, "SELECT total + 1 FROM revenue", "11", raw)[0] is False
    ok = {"r": ["SELECT total FROM revenue"]}
    assert verify([q | {"gold_alt": [None]}], raw, ok, model) == 0
    assert verify([q | {"gold_alt": [None]}], raw, {"r": ["SELECT 9"]}, model) == 1
    assert verify([q | {"gold_alt": [None]}], raw, {}, model) == 1  # a question the model can't answer counts as a failure


def test_a_state_can_be_spelled_out():  # the dbt marts have a table of state names; the gold has codes
    con = duckdb.connect()
    q = {"type": "scalar", "question": ["Which state?"], "gold": ["SELECT 'ND'"], "spelled": {"North Dakota": "ND"}, "says": ["ND", "North Dakota"]}
    assert score(q, con, "SELECT 'north dakota', 47.3", "North Dakota, at $47.32.")[0]
    assert not score(q, con, "SELECT 'South Dakota'", "South Dakota.")[0]
    assert not score({**q, "spelled": {}}, con, "SELECT 'North Dakota'", "North Dakota.")[0]


def test_the_published_suites_load():
    root = pathlib.Path(__file__).parents[1] / "suites"
    assert [len(load(root / s / "questions.yaml")) for s in ("medicare", "nyc_taxi")] == [60, 12]


def test_only_with_an_unknown_id_errors_and_names_it(monkeypatch, capsys):
    monkeypatch.setattr(run_module, "load", lambda suite: [{"id": "known-q"}])
    argv = ["truthtable", "suite.yaml", "w.duckdb", "out.jsonl",
            "--model", "m", "--cmd", "true", "--only", "known-q", "typo-q"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exc:
        run_module.main()
    assert exc.value.code == 2
    assert "typo-q" in capsys.readouterr().err
