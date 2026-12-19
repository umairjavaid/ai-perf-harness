#!/usr/bin/env python3
"""Benchmark a local model server the way Claude Code uses it.

Launches the deployment described in a serve config (or uses one already running with --external),
then replays scripted Claude Code style agent sessions against the Anthropic Messages endpoint
(/v1/messages, streaming, tools, a long shared system prompt, growing tool-result history,
concurrent sessions like a main agent plus subagents). Prints one JSON line per trial, which is the
format `perfctl capture` reads.

The workload is fixed by this file and its flags, so it belongs in the recipe (and the recipe hash).
The serve config is the thing being optimized, so it does not.

Per-trial keys:
  session_ms      mean wall time to finish one scripted agent session (the user-facing outcome)
  ttft_ms_p50/p90 time to first streamed token per request
  tpot_ms_p50     time per output token after the first
  e2e_ms_p50      request latency
  e2e_ms_p95      tail request latency over all requests of the trial (a guard: a faster mean must not hide a slower tail)
  output_tok_s    output tokens per second across all sessions
  prefill_tok_s   uncached prompt tokens processed per second of TTFT
  prefix_cache_hit_rate  from the server's /metrics, when it exposes prefix cache counters
  preemptions     scheduler preemptions during the trial (from /metrics)
  quality_score   fraction of fixed answer probes the model gets right (greedy decoding)
  tool_call_rate  fraction of tool probes answered with the right tool call
  server_mem_gb   resident memory of the server process tree (launched mode only)
Standard library only.
"""
import argparse
import http.client
import json
import os
import re
import signal
import statistics as st
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

# ---------------------------------------------------------------- workload (fixed, deterministic)

_RULES = [
    "You are an interactive coding agent that helps users with software engineering tasks.",
    "Use the tools available to you to read files, search code, edit files and run commands.",
    "Before editing a file, read it. Keep changes minimal and match the existing style.",
    "Never invent file contents. If you are unsure, read the file or run a command to check.",
    "When you run commands, prefer non-interactive flags and explain failures briefly.",
    "Answer concisely. Do not add explanations the user did not ask for.",
    "When a task needs several steps, do them in order and verify each one.",
    "Respect the repository's conventions, tests and lint rules.",
    "If a test fails, read the failure, find the cause, fix it, and run the test again.",
    "Do not commit or push unless the user asks you to.",
]

TOOLS = [
    {"name": "Read", "description": "Read a file from the local filesystem. Returns its contents with line numbers.",
     "input_schema": {"type": "object", "properties": {"file_path": {"type": "string", "description": "Absolute or repo-relative path"},
                                                       "offset": {"type": "integer"}, "limit": {"type": "integer"}},
                      "required": ["file_path"]}},
    {"name": "Edit", "description": "Replace an exact string in a file with a new string.",
     "input_schema": {"type": "object", "properties": {"file_path": {"type": "string"}, "old_string": {"type": "string"},
                                                       "new_string": {"type": "string"}},
                      "required": ["file_path", "old_string", "new_string"]}},
    {"name": "Bash", "description": "Run a shell command and return its output.",
     "input_schema": {"type": "object", "properties": {"command": {"type": "string"}, "timeout": {"type": "integer"}},
                      "required": ["command"]}},
    {"name": "Grep", "description": "Search file contents with a regular expression.",
     "input_schema": {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
                      "required": ["pattern"]}},
]


def system_prompt(words):
    """A long, fixed system prompt, like a coding agent's (Claude Code's is well over 10k tokens)."""
    out, i = [], 0
    while sum(len(s.split()) for s in out) < words:
        out.append(f"{i // len(_RULES) + 1}.{i % len(_RULES) + 1} {_RULES[i % len(_RULES)]}")
        i += 1
    return "\n".join(out)


def source_file(n, lines):
    """Deterministic fake source file returned by a scripted tool call."""
    body = [f"# module_{n}.py"]
    for j in range(lines):
        body.append(f"def handler_{n}_{j}(request, limit={j % 7 + 1}):\n    items = request.get('items', [])[:limit]\n"
                    f"    return {{'count': len(items), 'id': {n * 100 + j}}}")
    return "\n".join(body)


def session_requests(trial, sid, turns, file_lines):
    """The message lists a scripted agent session sends, one per turn, each extending the last."""
    msgs = [{"role": "user", "content": f"[session {trial}-{sid}] The handlers in this repo return the wrong count "
                                        f"when limit is 0. Find and fix it."}]
    reqs = []
    for t in range(turns):
        reqs.append([dict(m) for m in msgs])
        tid = f"toolu_{trial}_{sid}_{t}"
        path = f"src/module_{sid * 10 + t}.py"
        msgs.append({"role": "assistant", "content": [
            {"type": "text", "text": f"Let me read {path}."},
            {"type": "tool_use", "id": tid, "name": "Read", "input": {"file_path": path}}]})
        msgs.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": source_file(sid * 10 + t, file_lines)}]})
    return reqs


TEXT_PROBES = [
    ("What is 17 * 23? Reply with only the number.", r"\b391\b"),
    ("What is 144 / 12? Reply with only the number.", r"\b12\b"),
    ("Reply with exactly the word: banana", r"banana"),
    ("Which Python keyword defines a function? Reply with only the keyword.", r"\bdef\b"),
    ("What is the capital of France? Reply with one word.", r"Paris"),
    ("Write a Python expression that reverses the list xs. Reply with only the expression.", r"xs\[::-1\]|reversed\(xs\)"),
    ("What does HTTP status code 404 mean? Answer in at most three words.", r"(?i)not found"),
    ("Is 97 a prime number? Reply yes or no.", r"(?i)\byes\b"),
]
TOOL_PROBES = [
    ("Read the file src/app.py.", "Read", "file_path", "app.py"),
    ("Run the command: pytest -q", "Bash", "command", "pytest"),
    ("Search the code for the pattern TODO.", "Grep", "pattern", "TODO"),
    ("Show me the contents of README.md.", "Read", "file_path", "README.md"),
]

# ---------------------------------------------------------------- HTTP client for /v1/messages


class Client:
    def __init__(self, url, model, timeout):
        u = urllib.parse.urlparse(url)
        self.host, self.port, self.model, self.timeout = u.hostname, u.port or 80, model, timeout

    def _conn(self):
        return http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)

    def get(self, path):
        c = self._conn()
        try:
            c.request("GET", path)
            r = c.getresponse()
            return r.status, r.read().decode("utf-8", "replace")
        finally:
            c.close()

    def message(self, system, messages, max_tokens, tools=None, stream=True):
        """Send one Messages request. Returns timings, token counts, text and tool calls."""
        body = {"model": self.model, "max_tokens": max_tokens, "temperature": 0, "messages": messages, "stream": stream}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = tools
        c = self._conn()
        t0 = time.perf_counter()
        c.request("POST", "/v1/messages", json.dumps(body),
                  {"content-type": "application/json", "x-api-key": "dummy", "anthropic-version": "2023-06-01"})
        r = c.getresponse()
        if r.status != 200:
            raise RuntimeError(f"/v1/messages HTTP {r.status}: {r.read()[:500]!r}")
        res = {"ttft": None, "in_tok": None, "out_tok": None, "deltas": 0, "text": "", "tools": []}
        if not stream:
            d = json.loads(r.read())
            res["e2e"] = time.perf_counter() - t0
            for b in d.get("content", []):
                if b.get("type") == "text":
                    res["text"] += b.get("text", "")
                elif b.get("type") == "tool_use":
                    res["tools"].append({"name": b.get("name"), "input": b.get("input") or {}})
            u = d.get("usage") or {}
            res["in_tok"], res["out_tok"] = u.get("input_tokens"), u.get("output_tokens")
            c.close()
            return res
        cur_tool = None
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                ev = json.loads(line[5:].strip())
            except ValueError:
                continue
            typ = ev.get("type")
            if typ == "message_start":
                res["in_tok"] = (ev.get("message", {}).get("usage") or {}).get("input_tokens")
            elif typ == "content_block_start":
                b = ev.get("content_block") or {}
                if b.get("type") == "tool_use":
                    cur_tool = {"name": b.get("name"), "json": ""}
            elif typ == "content_block_delta":
                if res["ttft"] is None:
                    res["ttft"] = time.perf_counter() - t0
                res["deltas"] += 1
                d = ev.get("delta") or {}
                if d.get("type") == "text_delta":
                    res["text"] += d.get("text", "")
                elif d.get("type") == "input_json_delta" and cur_tool is not None:
                    cur_tool["json"] += d.get("partial_json", "")
            elif typ == "content_block_stop" and cur_tool is not None:
                try:
                    inp = json.loads(cur_tool["json"] or "{}")
                except ValueError:
                    inp = {"_raw": cur_tool["json"]}
                res["tools"].append({"name": cur_tool["name"], "input": inp})
                cur_tool = None
            elif typ == "message_delta":
                out = (ev.get("usage") or {}).get("output_tokens")
                if out is not None:
                    res["out_tok"] = out
            elif typ == "message_stop":
                break
        res["e2e"] = time.perf_counter() - t0
        if res["ttft"] is None:
            res["ttft"] = res["e2e"]
        if res["out_tok"] is None:
            res["out_tok"] = res["deltas"]
        c.close()
        return res


def scrape(client):
    """Counters from the Prometheus /metrics endpoint that explain the outcome."""
    try:
        status, text = client.get("/metrics")
    except OSError:
        return {}
    if status != 200:
        return {}
    want = {"hits": r"^vllm:prefix_cache_hits(_total)?\{", "queries": r"^vllm:prefix_cache_queries(_total)?\{",
            "preemptions": r"^vllm:num_preemptions(_total)?\{", "prompt_tokens": r"^vllm:prompt_tokens(_total)?\{"}
    out = {}
    for line in text.splitlines():
        for k, pat in want.items():
            if re.match(pat, line):
                try:
                    out[k] = out.get(k, 0.0) + float(line.rsplit(" ", 1)[1])
                except (ValueError, IndexError):
                    pass
    return out

# ---------------------------------------------------------------- server lifecycle


def tree_rss_gb(pid):
    """Resident memory of a process and its descendants, from /proc."""
    children = {}
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
                children.setdefault(ppid, []).append(int(p.name))
            except (OSError, IndexError, ValueError):
                pass
    total, stack = 0, [pid]
    while stack:
        q = stack.pop()
        stack.extend(children.get(q, []))
        try:
            for line in Path(f"/proc/{q}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except OSError:
            pass
    return round(total / 1024 / 1024, 3)


def gpu_mem_gb():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
        return round(sum(float(x) for x in r.stdout.split()) / 1024, 3) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _cpulist(cpus):
    cpus, out, i = sorted(cpus), [], 0
    while i < len(cpus):
        j = i
        while j + 1 < len(cpus) and cpus[j + 1] == cpus[j] + 1:
            j += 1
        out.append(str(cpus[i]) if i == j else f"{cpus[i]}-{cpus[j]}")
        i = j + 1
    return ",".join(out)


def safety_env(cfg):
    """Explicit, bounded defaults for vLLM's CPU backend so it never sizes itself from all of RAM or all cores.

    Applied identically to every deployment unless the serve config sets the variable itself. The KV cache
    size defaults to 4 GiB; threads bind to the CPUs this process may use (the resource guard's set), minus one
    for the API server.
    """
    cpus = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else list(range(os.cpu_count() or 1))
    work = cpus[:-1] if len(cpus) > 2 else cpus
    return {"VLLM_CPU_KVCACHE_SPACE": str(cfg.get("cpu_kv_cache_gib", 4)), "VLLM_CPU_OMP_THREADS_BIND": _cpulist(work)}


def gpu_memory_args(cmd, env):
    """Keep vLLM inside the GPU memory budget from `perfctl capture` / `perfctl guard`.

    vLLM preallocates 90% of the card by default, which starves a display on the same GPU. The guard exports
    AIPERF_GPU_MEMORY_FRACTION (budget / card size); a serve config may set a lower value, never a higher one.
    """
    frac = env.get("AIPERF_GPU_MEMORY_FRACTION")
    if not frac or env.get("VLLM_MODE") == "cpu":
        return cmd
    frac, cmd = float(frac), list(cmd)
    for i, a in enumerate(cmd):
        if a == "--gpu-memory-utilization" and i + 1 < len(cmd):
            cmd[i + 1] = str(min(float(cmd[i + 1]), frac))
            return cmd
        if a.startswith("--gpu-memory-utilization="):
            cmd[i] = f"--gpu-memory-utilization={min(float(a.split('=', 1)[1]), frac)}"
            return cmd
    return cmd + ["--gpu-memory-utilization", str(frac)]


class Server:
    def __init__(self, cfg, log_path):
        self.cfg, self.log_path, self.proc = cfg, log_path, None

    def start(self, client):
        cfg = self.cfg
        exe = cfg.get("vllm", "vllm")
        cmd = cfg["command"] if cfg.get("command") else [os.path.expanduser(exe), "serve", cfg["model"]]
        cmd = cmd + ["--served-model-name", cfg.get("served_name", "local-model"), "--port", str(cfg.get("port", 8000)),
                     "--host", "127.0.0.1"] + [str(a) for a in cfg.get("args", [])]
        env = dict(os.environ, **{k: str(v) for k, v in (cfg.get("env") or {}).items()})
        for k, v in safety_env(cfg).items():
            env.setdefault(k, v)
        cmd = gpu_memory_args(cmd, env)
        Path(self.log_path).parent.mkdir(parents=True, exist_ok=True)
        self.log = open(self.log_path, "w")
        self.log.write("$ " + " ".join(cmd) + "\n" + json.dumps(cfg.get("env") or {}) + "\n")
        self.log.flush()
        self.proc = subprocess.Popen(cmd, stdout=self.log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        deadline = time.time() + float(cfg.get("startup_timeout_s", 1200))
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(f"server exited with {self.proc.returncode} during startup; see {self.log_path}")
            try:
                if client.get("/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(2)
        raise RuntimeError(f"server not healthy after {cfg.get('startup_timeout_s', 1200)}s; see {self.log_path}")

    def rss_gb(self):
        return tree_rss_gb(self.proc.pid) if self.proc else None

    def stop(self):
        if not self.proc or self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(timeout=60)
        except (subprocess.TimeoutExpired, ProcessLookupError):
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.log.close()

# ---------------------------------------------------------------- benchmark


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else None


def run_session(client, system, reqs, max_tokens, sink):
    t0 = time.perf_counter()
    for msgs in reqs:
        sink.append(client.message(system, msgs, max_tokens, tools=TOOLS))
    return time.perf_counter() - t0


def run_trial(client, system, trial, a):
    results, sessions, threads = [], [], []
    lock = threading.Lock()

    def worker(sid):
        local = []
        dur = run_session(client, system, session_requests(trial, sid, a.turns, a.file_lines), a.max_tokens, local)
        with lock:
            results.extend(local)
            sessions.append(dur)

    before = scrape(client)
    t0 = time.perf_counter()
    for sid in range(a.sessions):
        th = threading.Thread(target=worker, args=(sid,))
        th.start()
        threads.append(th)
    for th in threads:
        th.join()
    wall = time.perf_counter() - t0
    after = scrape(client)
    if len(sessions) != a.sessions:
        raise RuntimeError("a session failed; see the error above")
    ttft = [r["ttft"] * 1000 for r in results]
    tpot = [(r["e2e"] - r["ttft"]) * 1000 / (r["out_tok"] - 1) for r in results if (r["out_tok"] or 0) > 1]
    row = {"trial": trial, "session_ms": round(st.mean(sessions) * 1000, 1),
           "ttft_ms_p50": round(pct(ttft, 0.5), 1), "ttft_ms_p90": round(pct(ttft, 0.9), 1),
           "tpot_ms_p50": round(pct(tpot, 0.5), 2) if tpot else None,
           "e2e_ms_p50": round(pct([r["e2e"] * 1000 for r in results], 0.5), 1),
           "e2e_ms_p95": round(pct([r["e2e"] * 1000 for r in results], 0.95), 1),
           "output_tok_s": round(sum(r["out_tok"] or 0 for r in results) / wall, 2),
           "requests": len(results), "input_tokens": sum(r["in_tok"] or 0 for r in results),
           "output_tokens": sum(r["out_tok"] or 0 for r in results)}
    dq = after.get("queries", 0) - before.get("queries", 0)
    if dq > 0:
        row["prefix_cache_hit_rate"] = round((after.get("hits", 0) - before.get("hits", 0)) / dq, 4)
    if "preemptions" in after:
        row["preemptions"] = after["preemptions"] - before.get("preemptions", 0)
    hit = row.get("prefix_cache_hit_rate", 0.0)
    ttft_total = sum(r["ttft"] for r in results)
    if ttft_total > 0:
        row["prefill_tok_s"] = round(row["input_tokens"] * (1 - hit) / ttft_total, 1)
    return row


def quality(client, max_tokens):
    text_ok = 0
    for prompt, pat in TEXT_PROBES:
        r = client.message(None, [{"role": "user", "content": prompt}], max_tokens, stream=False)
        text_ok += bool(re.search(pat, r["text"]))
    tool_ok = 0
    for prompt, name, key, needle in TOOL_PROBES:
        r = client.message("You are a coding agent. Use a tool to do what the user asks.",
                           [{"role": "user", "content": prompt}], max_tokens, tools=TOOLS, stream=False)
        tool_ok += any(t["name"] == name and needle in str(t["input"].get(key, "")) for t in r["tools"])
    return round(text_ok / len(TEXT_PROBES), 3), round(tool_ok / len(TOOL_PROBES), 3)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--serve", help="serve config JSON (launch this deployment)")
    p.add_argument("--external", help="URL of a server that is already running, e.g. http://127.0.0.1:8000")
    p.add_argument("--model", help="served model name (defaults to the config's served_name)")
    p.add_argument("--trials", type=int, default=5)
    p.add_argument("--warmup", type=int, default=1, help="untimed trials first (fills the shared system-prompt cache)")
    p.add_argument("--sessions", type=int, default=2, help="concurrent agent sessions per trial")
    p.add_argument("--turns", type=int, default=4, help="requests per session")
    p.add_argument("--system-words", type=int, default=2500)
    p.add_argument("--file-lines", type=int, default=20, help="functions per scripted tool-result file")
    p.add_argument("--max-tokens", type=int, default=96)
    p.add_argument("--timeout", type=float, default=900)
    p.add_argument("--log", default="logs/server.log")
    p.add_argument("--no-quality", action="store_true")
    a = p.parse_args(argv)
    if not (a.serve or a.external):
        p.error("give --serve CONFIG or --external URL")
    cfg = json.loads(Path(a.serve).read_text()) if a.serve else {}
    url = a.external or f"http://127.0.0.1:{cfg.get('port', 8000)}"
    client = Client(url, a.model or cfg.get("served_name", "local-model"), a.timeout)
    server = Server(cfg, a.log) if a.serve and not a.external else None
    try:
        if server:
            t0 = time.time()
            server.start(client)
            print(f"# server healthy after {time.time() - t0:.0f}s", file=sys.stderr)
        system = system_prompt(a.system_words)
        for w in range(a.warmup):
            run_trial(client, system, f"w{w}", a)
        q, tc = (None, None) if a.no_quality else quality(client, 32)
        for t in range(a.trials):
            row = run_trial(client, system, t, a)
            if q is not None:
                row["quality_score"], row["tool_call_rate"] = q, tc
            if server:
                row["server_mem_gb"] = server.rss_gb()
            g = gpu_mem_gb()
            if g is not None:
                row["gpu_mem_gb"] = g
            print(json.dumps(row), flush=True)
    finally:
        if server:
            server.stop()


if __name__ == "__main__":
    main()
