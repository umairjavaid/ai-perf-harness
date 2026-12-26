#!/usr/bin/env python3
"""Record what Claude Code sends to hooks when the main session delegates to an agent. No model provider and no account: a
stand-in model (stub_model.py) answers the client's calls on localhost and scripts one delegation.

  python3 tests/client/record_hooks.py --out /tmp/hooks      # writes agent_answers.jsonl, agent_empty.jsonl, agent_model_error.jsonl

Compare the result with tests/fixtures/hooks/claude-<version>/ when the client changes. Needs `claude` on PATH. Not run in CI.
"""
import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DUMP = "import json, os, sys\nwith open(os.environ['DUMP'], 'a') as f:\n    f.write(json.dumps(json.load(sys.stdin)) + '\\n')\n"
EVENTS = ["PreToolUse", "PostToolUse", "SubagentStart", "SubagentStop", "Stop", "UserPromptSubmit", "SessionStart"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def record(mode: str, out: Path, work: Path) -> Path:
    home, proj = work / "home", work / "proj"
    (home / ".claude/agents").mkdir(parents=True, exist_ok=True)
    proj.mkdir(exist_ok=True)
    (work / "dump.py").write_text(DUMP)
    (home / ".claude/agents/probe.md").write_text("---\nname: probe\ndescription: Probe agent for hook tests\ntools: Read\n---\nAnswer briefly.\n")
    hook = {"type": "command", "command": f"{sys.executable} {work / 'dump.py'}"}
    settings = {"hooks": {e: [dict({"hooks": [hook]}, **({"matcher": "*"} if "Tool" in e else {}))] for e in EVENTS}}
    (home / ".claude/settings.json").write_text(json.dumps(settings))  # user settings: project hooks need a trusted folder
    port, dump = free_port(), out / f"agent_{ {'ok': 'answers', 'empty': 'empty', 'error': 'model_error'}[mode] }.jsonl".replace(" ", "")
    dump.unlink(missing_ok=True)
    stub = subprocess.Popen([sys.executable, str(HERE / "stub_model.py"), str(port), mode], cwd=work)
    try:
        time.sleep(1)
        env = dict(os.environ, HOME=str(home), ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}", ANTHROPIC_API_KEY="sk-stand-in",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DUMP=str(dump))
        subprocess.run(["claude", "-p", "delegate", "--permission-mode", "bypassPermissions", "--model", "claude-sonnet-4-5"], cwd=proj, env=env, timeout=180,
                       capture_output=True, text=True)
    finally:
        stub.terminate()
    return dump


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("claude is not on PATH")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for mode in ("ok", "empty", "error"):
        with tempfile.TemporaryDirectory() as t:
            f = record(mode, out, Path(t))
            events = [json.loads(x)["hook_event_name"] for x in f.read_text().splitlines()] if f.exists() else []
            print(f"{f.name}: {events}")


if __name__ == "__main__":
    main()
