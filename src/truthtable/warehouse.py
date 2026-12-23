"""Sandboxed, read-only access to the warehouse, for agents and for scoring."""
import threading

import duckdb


def connect(path):
    """Agent SQL is untrusted: no writes, no file/network access (read_csv, COPY, ATTACH,
    INSTALL), and lock_configuration stops a SET from undoing either."""
    return duckdb.connect(path, read_only=True, config={
        "enable_external_access": False,
        "lock_configuration": True,
    })


def run_sql(con, sql, timeout=30, max_rows=None):
    """Run one query. Returns (columns, rows, truncated).

    max_rows caps what an agent sees (truncated says more existed); scoring passes None.
    Raises TimeoutError after `timeout` seconds; the connection stays usable.
    """
    timer = threading.Timer(timeout, con.interrupt)
    timer.start()
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchall() if max_rows is None else cur.fetchmany(max_rows + 1)
    except duckdb.InterruptException as e:
        raise TimeoutError(f"query exceeded {timeout}s") from e
    finally:
        timer.cancel()
    truncated = max_rows is not None and len(rows) > max_rows
    return cols, rows[:max_rows] if truncated else rows, truncated
