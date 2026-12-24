"""Sandboxed, read-only access to the warehouse, for agents and for scoring."""
import threading

import duckdb


def connect(path):
    """Agent SQL is untrusted: no writes, no file/network access (read_csv, COPY, ATTACH,
    INSTALL), a cap on spilling to disk, and lock_configuration stops a SET from undoing any of it."""
    return duckdb.connect(path, read_only=True, config={
        "enable_external_access": False,
        "max_temp_directory_size": "10GB",
        "lock_configuration": True,
    })


def run_sql(con, sql, timeout=30, max_rows=None):
    """Run one query. Returns (columns, rows, truncated).

    Each call gets its own cursor, so a temp macro or an aborted transaction left by one agent query
    can't change what a later query, or the gold SQL, returns.
    max_rows caps the rows fetched; truncated says more existed.
    Raises TimeoutError after `timeout` seconds; the connection stays usable.
    """
    cur = con.cursor()
    timer = threading.Timer(timeout, cur.interrupt)
    timer.start()
    try:
        cur.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchall() if max_rows is None else cur.fetchmany(max_rows + 1)
    except duckdb.InterruptException as e:
        raise TimeoutError(f"query exceeded {timeout}s") from e
    finally:
        timer.cancel()
        cur.close()
    truncated = max_rows is not None and len(rows) > max_rows
    return cols, rows[:max_rows] if truncated else rows, truncated
