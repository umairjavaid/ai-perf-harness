#!/usr/bin/env python3
"""A stand-in for `vllm serve` used by tests: /health, /metrics, streaming /v1/messages with tool calls."""
import argparse
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

p = argparse.ArgumentParser()
p.add_argument("model", nargs="?")
p.add_argument("--port", type=int, default=8000)
p.add_argument("--host", default="127.0.0.1")
p.add_argument("--served-model-name")
p.add_argument("--delay", type=float, default=0.002)
a, _ = p.parse_known_args()
lock, counters, seen = threading.Lock(), {"hits": 0, "queries": 0}, set()
ANSWERS = {"17 * 23": "391", "144 / 12": "12", "banana": "banana", "keyword": "def", "France": "Paris",
           "reverses": "xs[::-1]", "404": "Not Found", "97": "yes"}
TOOLS = {"src/app.py": ("Read", {"file_path": "src/app.py"}), "pytest": ("Bash", {"command": "pytest -q"}),
         "TODO": ("Grep", {"pattern": "TODO"}), "README.md": ("Read", {"file_path": "README.md"})}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json"):
        b = body.encode()
        self.send_response(code)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, "")
        if self.path == "/metrics":
            with lock:
                return self._send(200, f'vllm:prefix_cache_hits_total{{model_name="m"}} {counters["hits"]}\n'
                                       f'vllm:prefix_cache_queries_total{{model_name="m"}} {counters["queries"]}\n'
                                       f'vllm:num_preemptions_total{{model_name="m"}} 0\n', "text/plain")
        self._send(404, "{}")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if body.get("model") != a.served_model_name:
            return self._send(404, json.dumps({"error": "model"}))
        prompt = json.dumps(body.get("messages")) + str(body.get("system", ""))
        words = len(prompt.split())
        with lock:  # crude prefix cache: system prompt counts as cached after first sight
            sys_words = len(str(body.get("system", "")).split())
            counters["queries"] += words
            if body.get("system") in seen:
                counters["hits"] += sys_words
            seen.add(body.get("system"))
        last = json.dumps(body["messages"][-1])
        tool = next((v for k, v in TOOLS.items() if k in last), None) if body.get("tools") else None
        text = next((v for k, v in ANSWERS.items() if k in last), "Looking at the handler, limit 0 slices to nothing.")
        if not body.get("stream"):
            content = [{"type": "tool_use", "id": "t1", "name": tool[0], "input": tool[1]}] if tool else [{"type": "text", "text": text}]
            return self._send(200, json.dumps({"content": content, "usage": {"input_tokens": words, "output_tokens": 5}}))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("connection", "close")
        self.end_headers()

        def ev(d):
            self.wfile.write(f"event: {d['type']}\ndata: {json.dumps(d)}\n\n".encode())
            self.wfile.flush()
        ev({"type": "message_start", "message": {"usage": {"input_tokens": words, "output_tokens": 0}}})
        time.sleep(a.delay * 5)
        toks = text.split()[: body["max_tokens"]]
        ev({"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}})
        for w in toks:
            ev({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": w + " "}})
            time.sleep(a.delay)
        ev({"type": "content_block_stop", "index": 0})
        ev({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": len(toks)}})
        ev({"type": "message_stop"})
        self.close_connection = True


ThreadingHTTPServer((a.host, a.port), H).serve_forever()
