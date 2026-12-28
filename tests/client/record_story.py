#!/usr/bin/env python3
"""One whole light mission through the real Claude Code, with a scripted stand-in for the model, to check that `perfctl story` tells what happened and
that its token counts are the client's own. No model provider and no account; localhost only. Needs `claude` on PATH. Not run in CI.

  python3 tests/client/record_story.py --out /tmp/story     # prints the story; fails when the counts differ from the client's

Two turns, as with a person: the first opens the mission, then the goal is confirmed from outside, then the second one measures, asks an agent, opens a
skill, is refused once, makes one version that is kept and one that is dropped, and closes.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from test_light import app, timers  # noqa: E402

P = f"python3 {ROOT / 'scripts' / 'perfctl.py'}"


def bash(cmd):
    return "Bash", {"command": cmd, "description": "step", "timeout": 600000}


def script(copy: Path) -> list:
    done = '--less none --does "app.py: score sums every row"'
    return [
        bash(f'{P} start "faster scoring" --guide gpu-waits-for-data --keep "loads the scores" --run "python3 app.py" --output out.json --device cpu --memory-gb 0.5'),
        "The goal is ready. Please confirm it.",
        bash(f"{P} measure"),
        ("Skill", {"skill": "aiperf:regime-diagnosis"}),
        ("Agent", {"subagent_type": "aiperf:diagnosis", "description": "find the slow part", "prompt": "Which part of app.py is slow, and why?"}),
        bash("nvidia-smi --gpu-reset"),
        bash(f'{P} check "load once" --part load --less none'),
        bash(f"{P} time -- python3 {copy}"),
        bash("sed -i s/0.5/0.05/ app.py"),
        bash(f'{P} check "read the scores once, not line by line" --part load {done}'),
        bash(f"{P} time -- python3 {copy}2"),
        bash("sed -i s/0.3/0.45/ app.py"),
        bash(f'{P} check "sum in blocks" --part score {done}'),
        bash(f'{P} close --stopped "the user has enough"'),
        "Done: the program is faster, and the record says by how much.",
    ]


class Model(BaseHTTPRequestHandler):
    protocol_version, steps, lock, sent = "HTTP/1.1", [], threading.Lock(), 0

    def log_message(self, *a):
        pass

    def reply(self, body, ctype):
        b = body.encode()
        self.send_response(200)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.reply("{}", "application/json")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if "count_tokens" in self.path:
            return self.reply('{"input_tokens": 10}', "application/json")
        with self.lock:
            Model.sent += 1
            n = Model.sent
            if "cc_is_subagent=true" in json.dumps(body.get("system", "")):
                say = "The load() step takes 0.5 of 0.8 seconds: it waits for each row."
            elif not body.get("tools") or not body.get("stream"):
                say = "faster scoring"
            else:
                say = Model.steps.pop(0) if Model.steps else "Nothing left to do."
        usage = {"input_tokens": 7 + n, "cache_read_input_tokens": 1000 * n, "cache_creation_input_tokens": 100, "output_tokens": 1}
        block = {"type": "text", "text": say} if isinstance(say, str) else {"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:12], "name": say[0], "input": say[1]}
        msg = {"id": "msg_" + uuid.uuid4().hex[:12], "type": "message", "role": "assistant", "model": body.get("model"), "stop_sequence": None}
        stop = "end_turn" if isinstance(say, str) else "tool_use"
        if not body.get("stream"):
            return self.reply(json.dumps({**msg, "content": [block], "stop_reason": stop, "usage": {**usage, "output_tokens": 20 + n}}), "application/json")
        delta = {"type": "text_delta", "text": say} if isinstance(say, str) else {"type": "input_json_delta", "partial_json": json.dumps(say[1])}
        events = [{"type": "message_start", "message": {**msg, "content": [], "stop_reason": None, "usage": usage}},
                  {"type": "content_block_start", "index": 0, "content_block": {**block, **({"text": ""} if isinstance(say, str) else {"input": {}})}},
                  {"type": "content_block_delta", "index": 0, "delta": delta}, {"type": "content_block_stop", "index": 0},
                  {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20 + n}}, {"type": "message_stop"}]
        self.reply("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="a new folder")
    out = Path(ap.parse_args().out).resolve()
    if not shutil.which("claude"):
        sys.exit("claude is not on PATH")
    home, proj, scratch = out / "home", out / "project", out / "scratch"
    for d in (home / ".claude", proj, scratch):
        d.mkdir(parents=True)
    (proj / "app.py").write_text(app(0.5, 0.3))
    for name, load in (("copy.py", 0.5), ("copy.py2", 0.05)):
        (scratch / name).write_text(timers(load=load, score=0.3) + f"open({str(scratch / 'out.json')!r}, 'w').write('{{\"total\": 4950}}')\n")
    Model.steps = script(scratch / "copy.py")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
    env.update(HOME=str(home), ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}", ANTHROPIC_API_KEY="sk-stand-in", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
               AIPERF_UNATTENDED="1", AIPERF_MEMORY_DIR=str(out / "memory"), AIPERF_LOCK_DIR=str(out / "locks"), IS_SANDBOX="1")
    claude = ["claude", "-p", "--plugin-dir", str(ROOT), "--permission-mode", "bypassPermissions", "--model", "claude-sonnet-4-5", "--output-format", "json"]
    for turn, more in (("/aiperf:perf make app.py faster", []), ("confirmed, go on", ["--continue"])):
        r = subprocess.run([*claude, *more, turn], cwd=proj, env=env, capture_output=True, text=True, timeout=900)
        (out / f"turn{len(more)}.json").write_text(r.stdout + r.stderr)
        if not more:
            subprocess.run([*P.split(), "confirm-slo", "--by", "tester"], cwd=proj, env=env, check=True, capture_output=True)
    print((proj / ".perf/reports/story.md").read_text())
    usage = json.loads((proj / ".perf/usage.json").read_text())
    mine = [c for s in usage.values() for c in s["calls"]]
    ours = {"inputTokens": 3, "cacheReadInputTokens": 4, "cacheCreationInputTokens": 5, "outputTokens": 6}
    states = [json.loads(x) for f in (home / ".claude/projects").glob("*/*.jsonl") for x in f.read_text().splitlines() if '"cost-state"' in x]
    theirs = {k: sum(u.get(k, 0) for u in states[-1]["modelUsage"].values()) for k in ours} if states else {}
    counted = {k: sum(c[i] for c in mine) for k, i in ours.items()}
    print("counted by AIPERF:", counted, "\nthe client's own: ", theirs)
    sys.exit(0 if counted == theirs else "the counts differ")


if __name__ == "__main__":
    main()
