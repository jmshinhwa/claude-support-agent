#!/usr/bin/env python3
"""Offline: each provider adapter talks to a local fake that checks the documented request shape and answers in that
provider's documented response shape (text + one tool call + usage). python3 common/test_llm.py"""
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SEEN = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append({"path": self.path, "h": {k.lower(): v for k, v in self.headers.items()}, "body": body})
        tool_turn = len(SEEN) % 2 == 1
        if self.path.endswith("/chat/completions"):
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "lookup_order", "arguments": "{\"order_id\": \"A1\"}"}}]} if tool_turn else {"role": "assistant", "content": "done"}
            out = {"choices": [{"message": msg}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        elif self.path.endswith("/v1/messages"):
            content = [{"type": "thinking", "thinking": "", "signature": "sig"}] + ([{"type": "tool_use", "id": "toolu_1", "name": "lookup_order", "input": {"order_id": "A1"}}] if tool_turn else [{"type": "text", "text": "done"}])
            out = {"content": content, "stop_reason": "tool_use" if tool_turn else "end_turn", "usage": {"input_tokens": 10, "output_tokens": 5}}
        else:
            parts = [{"functionCall": {"name": "lookup_order", "args": {"order_id": "A1"}}, "thoughtSignature": "s"}] if tool_turn else [{"text": "done"}]
            out = {"candidates": [{"content": {"role": "model", "parts": parts}}], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}
        b = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


s = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=s.serve_forever, daemon=True).start()
B = "http://127.0.0.1:%d" % s.server_address[1]
os.environ.update(OPENAI_BASE_URL=B + "/v1", ANTHROPIC_BASE_URL=B, GEMINI_BASE_URL=B + "/v1beta",
                  OPENAI_API_KEY="k-o", ANTHROPIC_API_KEY="k-a", GEMINI_API_KEY="k-g")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common.llm import Chat   # noqa: E402

TOOLS = [{"name": "lookup_order", "description": "d", "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}]
fails = 0
for prov in ("openai", "anthropic", "gemini"):
    SEEN.clear()
    c = Chat(provider=prov, system="sys", tools=TOOLS)
    t1 = c.user("where is A1")
    t2 = c.tool_results([(t1.calls[0], "{\"status\": \"shipped\"}")])
    r1, r2 = SEEN[0], SEEN[1]
    checks = {
        "tool call parsed": t1.calls and t1.calls[0]["name"] == "lookup_order" and t1.calls[0]["args"] == {"order_id": "A1"},
        "final text": t2.text == "done",
        "usage summed": c.usage["in"] == 20 and c.usage["out"] == 10,
    }
    if prov == "openai":
        checks["auth Bearer"] = r1["h"].get("authorization") == "Bearer k-o"
        checks["system first + tools as functions"] = r1["body"]["messages"][0]["role"] == "system" and r1["body"]["tools"][0]["type"] == "function"
        checks["tool result as role=tool with id"] = r2["body"]["messages"][-1] == {"role": "tool", "tool_call_id": "call_1", "content": "{\"status\": \"shipped\"}"}
    if prov == "anthropic":
        checks["x-api-key + anthropic-version"] = r1["h"].get("x-api-key") == "k-a" and r1["h"].get("anthropic-version") == "2026-10-21"
        checks["system top-level, input_schema, no temperature"] = r1["body"]["system"] == "sys" and "input_schema" in r1["body"]["tools"][0] and "temperature" not in r1["body"]
        checks["thinking block sent back unchanged"] = r2["body"]["messages"][1]["content"][0]["type"] == "thinking"
        checks["tool_result with tool_use_id"] = r2["body"]["messages"][-1]["content"][0] == {"type": "tool_result", "tool_use_id": "toolu_1", "content": "{\"status\": \"shipped\"}"}
    if prov == "gemini":
        checks["x-goog-api-key + :generateContent"] = r1["h"].get("x-goog-api-key") == "k-g" and r1["path"].endswith("/models/gemini-2.5-flash:generateContent")
        checks["systemInstruction + functionDeclarations"] = r1["body"]["systemInstruction"]["parts"][0]["text"] == "sys" and r1["body"]["tools"][0]["functionDeclarations"][0]["name"] == "lookup_order"
        checks["model turn (with thoughtSignature) sent back"] = r2["body"]["contents"][1]["parts"][0].get("thoughtSignature") == "s"
        checks["functionResponse by name"] = r2["body"]["contents"][-1]["parts"][0]["functionResponse"]["name"] == "lookup_order"
    for k, v in checks.items():
        print(("ok   " if v else "FAIL ") + prov + ": " + k)
        fails += not v
print("\n%d failed" % fails)
sys.exit(1 if fails else 0)
