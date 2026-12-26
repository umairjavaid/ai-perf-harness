"""A scripted stand-in for the Anthropic Messages API, for tests/client/record_hooks.py. The main session delegates once to the agent
`probe`, then ends. Mode ok: the agent answers; empty: it ends with nothing to say; error: its model call fails. Localhost only."""
import json, sys, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
MODE = sys.argv[2] if len(sys.argv) > 2 else "ok"   # ok | empty
LOG = open("requests.log", "a")  # in the recorder's temporary folder

def sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)

def message(blocks, stop):
    mid = "msg_" + uuid.uuid4().hex[:12]
    ev = [{"type": "message_start", "message": {"id": mid, "type": "message", "role": "assistant", "model": "claude-x", "content": [],
           "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}}]
    for i, b in enumerate(blocks):
        if b["type"] == "text":
            ev += [{"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}},
                   {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": b["text"]}}]
        else:
            ev += [{"type": "content_block_start", "index": i, "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}},
                   {"type": "content_block_delta", "index": i, "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}}]
        ev.append({"type": "content_block_stop", "index": i})
    ev += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}}, {"type": "message_stop"}]
    return sse(ev)

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def send(self, code, body, ctype):
        b = body.encode(); self.send_response(code); self.send_header("content-type", ctype); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.send(200, "{}", "application/json")
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        if "count_tokens" in self.path:
            return self.send(200, json.dumps({"input_tokens": 10}), "application/json")
        tools = [t.get("name") for t in body.get("tools") or []]
        msgs = body.get("messages") or []
        last = msgs[-1] if msgs else {}
        content = last.get("content") if isinstance(last.get("content"), list) else [{"type": "text", "text": str(last.get("content"))}]
        has_result = any(c.get("type") == "tool_result" for c in content if isinstance(c, dict))
        sysprompt = json.dumps(body.get("system", ""))
        LOG.write(json.dumps({"path": self.path, "tools": tools, "n": len(msgs), "has_result": has_result, "sys": sysprompt[:120]}) + "\n"); LOG.flush()
        deleg = "Task" if "Task" in tools else ("Agent" if "Agent" in tools else None)
        if "cc_is_subagent=true" in sysprompt and MODE == "error":
            return self.send(400, json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": "boom"}}), "application/json")
        if "cc_is_subagent=true" in sysprompt:  # the subagent
            blocks = [{"type": "text", "text": "" if MODE == "empty" else "FINDINGS: the loop in parse() takes 80% of the time"}]
            if MODE == "empty":
                blocks = [{"type": "text", "text": " "}]
            return self.send(200, message(blocks, "end_turn"), "text/event-stream")
        if deleg and len(msgs) == 1 and body.get("stream"):
            return self.send(200, message([{"type": "tool_use", "id": "toolu_" + uuid.uuid4().hex[:10], "name": deleg,
                                            "input": {"subagent_type": "probe", "description": "probe the program", "prompt": "Find the slow part."}}], "tool_use"), "text/event-stream")
        return self.send(200, message([{"type": "text", "text": "done"}], "end_turn"), "text/event-stream" if body.get("stream") else "application/json") if body.get("stream") else \
            self.send(200, json.dumps({"id": "msg_x", "type": "message", "role": "assistant", "model": "claude-x", "content": [{"type": "text", "text": "ok"}],
                                       "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}}), "application/json")

ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
