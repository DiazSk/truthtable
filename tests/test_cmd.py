import json
import shlex
import sys

import duckdb
import pytest

from truthtable.mcp_server import handle
from truthtable.run import run_cmd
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
