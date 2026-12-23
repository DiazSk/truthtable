"""The agent loop: one model, the four harness tools, one question.

Speaks the OpenAI chat-completions protocol over stdlib HTTP. Ollama (/v1), Gemini, and most
hosts serve it, so one loop covers every model with no SDK.
"""
import json
import re
import urllib.request

from truthtable.warehouse import run_sql

AGENT_ROWS = 50  # what the agent sees per query; scoring re-runs the final SQL uncapped

SYSTEM = """You are a data analyst. Answer the user's business question from the DuckDB \
warehouse described below. Explore with the tools, check your query's output, then call \
submit_answer exactly once with the final SQL and a short answer for a business stakeholder. \
If the data cannot answer the question, say so in the answer and explain why.

"""


def _fn(name, description, **params):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in params.items()},
        "required": list(params)}}}


TOOLS = [
    _fn("list_tables", "List every table as schema.table with its approximate row count."),
    _fn("describe_table", "List a table's columns and types.", table="schema.table, e.g. mart.dim_provider"),
    _fn("run_sql", f"Run one read-only DuckDB SQL query. Shows at most {AGENT_ROWS} rows.", sql="the query"),
    _fn("submit_answer", "Submit your final answer. Call once, last.",
        sql="the final SQL query that produces the answer, or empty if the data cannot answer it",
        answer="the answer for a business stakeholder, in one or two sentences"),
]


def schema_ddl(con):
    """Context level C0: every table, its columns, and its table comment (as a warehouse would show it)."""
    rows = run_sql(con, """SELECT c.schema_name || '.' || c.table_name, string_agg(c.column_name || ' ' || c.data_type, ', '
                           ORDER BY c.column_index), any_value(t.comment)
                           FROM duckdb_columns() c JOIN duckdb_tables() t USING (schema_name, table_name)
                           WHERE NOT c.internal GROUP BY 1 ORDER BY 1""")[1]
    return "\n".join(f"TABLE {t} ({cols})" + (f"  -- {note}" if note else "") for t, cols, note in rows)


def _result(cols, rows, truncated):
    return json.dumps({"columns": cols, "rows": rows, "truncated": truncated}, default=str)


def call_tool(con, name, args):
    """Run one tool call. Errors go back to the model as text so it can recover."""
    try:
        if name == "list_tables":
            return _result(*run_sql(con, "SELECT schema_name || '.' || table_name AS name, estimated_size AS approx_rows, "
                                         "comment FROM duckdb_tables() ORDER BY 1"))
        if name == "describe_table":
            t = str(args.get("table", "")).replace("'", "''")  # connection is sandboxed; this just keeps the SQL valid
            return _result(*run_sql(con, "SELECT column_name, data_type FROM duckdb_columns() "
                                         f"WHERE schema_name || '.' || table_name = '{t}' OR table_name = '{t}' "
                                         "ORDER BY column_index"))
        if name == "run_sql":
            return _result(*run_sql(con, str(args.get("sql", "")), max_rows=AGENT_ROWS))
        return json.dumps({"error": f"unknown tool {name!r}"})
    except Exception as e:  # SQL errors, timeouts: the model should see them and retry
        return json.dumps({"error": f"{type(e).__name__}: {e}"})


def _chat(base_url, model, messages, api_key):
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps({"model": model, "messages": messages, "tools": TOOLS}).encode(),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {api_key}"} if api_key else {})})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.load(r)["choices"][0]["message"]


def final_answer(msg):
    """A reply with no tool call ends the run, as in any agent loop: returns {sql, answer_text}.
    Returns None for an empty reply, which gets nudged instead.

    qwen3 via Ollama sometimes writes its submit_answer call as text ("submit_answer {...}"), and
    gpt-oss sends the bare arguments ({"answer": ..., "sql": ...}), rather than a tool call. That counts as the submission it plainly is; any other text is a final answer
    with no SQL.
    """
    text = (msg.get("content") or "").strip()
    i = text.find("submit_answer")
    # gpt-oss via Ollama sends the submission as bare JSON text: {"answer": ..., "sql": ...}
    j = text.find("{", i) if i >= 0 else (0 if text.startswith("{") else -1)
    if j >= 0:
        try:
            args = json.JSONDecoder().raw_decode(text[j:])[0]
            if isinstance(args, dict) and (i >= 0 or {"sql", "answer"} & args.keys()):
                return {"sql": args.get("sql") or "", "answer_text": args.get("answer") or ""}
        except json.JSONDecodeError:
            pass
    blocks = re.findall(r"```sql\s*(.*?)```", text, re.S | re.I)  # SQL shown in the prose is its receipt
    return {"sql": blocks[-1].strip() if blocks else "", "answer_text": text} if text else None


def run_agent(con, question, context, *, model, base_url, api_key=None, max_steps=12):
    """Returns {sql, answer_text, steps, messages}. sql and answer_text are None if the agent
    never answered within max_steps (failure E1)."""
    messages = [{"role": "system", "content": SYSTEM + context}, {"role": "user", "content": question}]
    for step in range(1, max_steps + 1):
        msg = _chat(base_url, model, messages, api_key)
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            if (final := final_answer(msg)) is not None:
                return {**final, "steps": step, "messages": messages}
            messages.append({"role": "user", "content": "Use the tools. When you have the answer, call submit_answer."})
            continue
        for c in calls:
            name, raw = c["function"]["name"], c["function"].get("arguments") or "{}"
            try:
                args = raw if isinstance(raw, dict) else json.loads(raw)
            except json.JSONDecodeError:
                args, name = {}, f"invalid_arguments:{name}"
            if name == "submit_answer":
                return {"sql": args.get("sql") or "", "answer_text": args.get("answer") or "",
                        "steps": step, "messages": messages}
            messages.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": call_tool(con, name, args)})
    return {"sql": None, "answer_text": None, "steps": max_steps, "messages": messages}
