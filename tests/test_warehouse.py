import time

import duckdb
import pytest

from truthtable.warehouse import connect, run_sql


@pytest.fixture
def con(tmp_path):
    path = str(tmp_path / "w.duckdb")
    with duckdb.connect(path) as rw:
        rw.execute("CREATE TABLE t AS SELECT range AS a FROM range(100)")
    c = connect(path)
    yield c
    c.close()


@pytest.mark.parametrize("sql", [
    "CREATE TABLE u (a INT)",                      # write
    "SELECT * FROM read_csv('/etc/hosts')",        # read a file
    "COPY t TO 'leak.csv'",                        # write a file
    "ATTACH 'other.duckdb'",                       # open another database
    "SET enable_external_access = true",           # undo the sandbox
])
def test_sandbox_blocks(con, sql):
    with pytest.raises(duckdb.Error):
        run_sql(con, sql)


def test_row_cap(con):
    cols, rows, truncated = run_sql(con, "SELECT a FROM t ORDER BY a", max_rows=50)
    assert cols == ["a"] and len(rows) == 50 and truncated
    assert run_sql(con, "SELECT a FROM t")[2] is False


def test_timeout_kills_query_and_connection_survives(con):
    slow = "SELECT count(*) FROM range(1000000) a, range(100000) b WHERE a.range + b.range = 7"
    start = time.monotonic()
    with pytest.raises(TimeoutError):
        run_sql(con, slow, timeout=1)
    assert time.monotonic() - start < 5
    assert run_sql(con, "SELECT 1")[1] == [(1,)]


def test_one_query_cannot_change_what_a_later_one_returns(con):
    run_sql(con, "CREATE TEMP MACRO sum(x) AS 0; SELECT 0")
    assert run_sql(con, "SELECT sum(a) FROM t")[1] == [(4950,)]
    with pytest.raises(duckdb.Error):
        run_sql(con, "BEGIN; SELECT nope")
    assert run_sql(con, "SELECT 1")[1] == [(1,)]
