"""Claude Code (claude -p) as a truthtable agent, through run.py's --cmd contract, on your Claude plan.

    uv run python -m truthtable.run SUITE DB OUT --model claude-code-sonnet \\
        --cmd "python -m truthtable.claude_code --model sonnet"

Claude Code sees the same system prompt and the same four tools as the built-in loop, served by
truthtable.mcp_server. Locked down: no built-in tools (no Bash, Read, web), no MCP servers but
ours, none of your settings, hooks, plugins or skills, and a temporary working directory so no
CLAUDE.md is found.
"""
import json
import os
import subprocess
import sys
import tempfile

from truthtable.agents import SYSTEM, TOOLS, final_answer

ALLOWED = ",".join(f"mcp__truthtable__{t['function']['name']}" for t in TOOLS)


def main():
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "sonnet"
    job = json.load(sys.stdin)
    with tempfile.TemporaryDirectory() as tmp:
        trace, cfg = os.path.join(tmp, "trace.jsonl"), os.path.join(tmp, "mcp.json")
        with open(cfg, "w") as f:
            json.dump({"mcpServers": {"truthtable": {
                "command": sys.executable,
                "args": ["-m", "truthtable.mcp_server", os.path.abspath(job["db_path"]), trace]}}}, f)
        p = subprocess.run(
            ["claude", "-p", job["question"], "--model", model, "--output-format", "json",
             "--system-prompt", SYSTEM + job["context"],
             "--tools", "", "--strict-mcp-config", "--mcp-config", cfg, "--allowedTools", ALLOWED,
             "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence"],
            cwd=tmp, capture_output=True, text=True, timeout=1800)
        calls = [json.loads(line) for line in open(trace)] if os.path.exists(trace) else []
    if p.returncode or not p.stdout.strip():
        sys.exit(f"claude exited {p.returncode}: {(p.stderr or p.stdout).strip()[-500:]}")
    res = json.loads(p.stdout)
    if res.get("is_error"):  # rate limit, auth, max turns: stop the run, don't score it
        sys.exit(f"claude error: {res.get('result')}")

    sub = next((c["args"] for c in calls if c["tool"] == "submit_answer"), None)
    out = {"sql": sub.get("sql") or "", "answer_text": sub.get("answer") or ""} if sub \
        else final_answer({"content": res.get("result") or ""}) or {"sql": None, "answer_text": None}
    meta = {k: res.get(k) for k in ("num_turns", "duration_ms", "total_cost_usd", "usage")}
    print(json.dumps({**out, "steps": res.get("num_turns"), "trace": calls, "meta": meta}))


if __name__ == "__main__":
    main()
