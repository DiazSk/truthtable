"""The four harness tools over MCP (stdio JSON-RPC), so CLI agents such as Claude Code get exactly
the tools the llm loop gives a model. Stdlib only: stdio MCP is newline-delimited JSON-RPC.

    python -m truthtable.mcp_server <db> <trace.jsonl>

Every tool call is appended to the trace file; submit_answer's arguments are the submission.
"""
import json
import sys

from truthtable.agents import TOOLS, call_tool
from truthtable.warehouse import connect


def handle(con, trace, msg):
    """Return the JSON-RPC reply for one request (None for a notification)."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "truthtable", "version": "0.1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": t["function"]["name"], "description": t["function"]["description"],
                             "inputSchema": t["function"]["parameters"]} for t in TOOLS]}
    elif method == "tools/call":
        name, args = msg["params"]["name"], msg["params"].get("arguments") or {}
        out = "Answer submitted." if name == "submit_answer" else call_tool(con, name, args)
        with open(trace, "a") as f:
            f.write(json.dumps({"tool": name, "args": args, "result": out}) + "\n")
        result = {"content": [{"type": "text", "text": out}]}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    con = connect(sys.argv[1])
    for line in sys.stdin:
        if line.strip() and (reply := handle(con, sys.argv[2], json.loads(line))) is not None:
            print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
