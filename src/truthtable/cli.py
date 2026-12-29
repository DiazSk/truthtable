"""truthtable: test AI data agents, and find out why each wrong answer is wrong."""
import importlib
import runpy
import sys

import yaml

COMMANDS = {  # name: (module, what it does)
    "demo": ("demo", "see what it catches, with no model or API key"),
    "check": ("suite", "prove that a suite's right answers agree with a second query"),
    "run": ("run", "run an agent over a suite and score every answer"),
    "report": ("report", "turn results into one HTML page"),
    "label": ("classify", "print the cause of each failure as CSV"),
    "rescore": ("rescore", "score saved answers again, without calling the model"),
    "audit": ("audit", "build a page for a person to check the failure labels"),
    "share": ("share", "strip a results file down to what's safe to publish"),
    "claude-code": ("claude_code", "Claude Code as an agent, for run --cmd"),
}


def main():
    name, args = (sys.argv[1] if len(sys.argv) > 1 else "--help"), sys.argv[2:]
    if name not in COMMANDS:
        print(f"{__doc__}\n\nusage: truthtable COMMAND [args]\n\n" + "\n".join(f"  {k:12} {what}" for k, (_, what) in COMMANDS.items())
              + "\n\nStart with: truthtable demo")
        sys.exit(name not in ("-h", "--help", "help"))
    module = f"truthtable.{COMMANDS[name][0]}"
    asked = args in (["-h"], ["--help"])
    if (asked and name in ("demo", "check", "label", "share", "claude-code")) or not args and name not in ("demo", "claude-code"):
        print(importlib.import_module(module + (".__main__" if name == "demo" else "")).__doc__.strip())
        return
    sys.argv = [f"truthtable {name}", *args]
    try:
        runpy.run_module(module, run_name="__main__")
    except yaml.YAMLError as exc:
        print(f"truthtable {name}: {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
