"""One small adapter for three model providers (plain HTTPS, Python stdlib only).

    from common.llm import Chat
    chat = Chat(provider="openai", model="gpt-4o-mini", system="...", tools=[...])
    turn = chat.user("hello")            # -> Turn(text, calls, usage)
    turn = chat.tool_results([(call, "result text"), ...])

Providers: openai (Chat Completions) · anthropic (Messages API) · gemini (generateContent) · mock (tests).
Keys come ONLY from the environment: OPENAI_API_KEY · ANTHROPIC_API_KEY · GEMINI_API_KEY. Never put a key in a file.
Tools use one neutral shape: {"name", "description", "parameters": <JSON schema>}.
"""
import json, os, time, urllib.request, urllib.error

# $ per 1M tokens (input, output). Used only to print what a run cost. Check the provider's pricing page before quoting a client.
PRICES = {
    "gpt-4o-mini": (0.15, 0.60), "gpt-4.1-mini": (0.40, 1.60), "gpt-5-mini": (0.25, 2.00),
    "claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00), "claude-opus-5-5": (4.00, 20.00),
    "gemini-2.5-flash": (0.30, 2.50),
}
DEFAULT_MODEL = {"openai": "gpt-4o-mini", "anthropic": "claude-haiku-5-5", "gemini": "gemini-2.5-flash", "mock": "mock"}
ENDPOINT = {  # overridable for tests or proxies
    "openai": os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
    "anthropic": os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
    "gemini": os.environ.get("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"),
}
ANTHROPIC_VERSION = "2026-10-21"


class LLMError(Exception):
    pass


class Turn:
    def __init__(self, text="", calls=None, usage=None, raw=None):
        self.text, self.calls, self.raw = text, calls or [], raw
        self.usage = usage or {"in": 0, "out": 0}

    def __repr__(self):
        return "Turn(text=%r, calls=%r)" % (self.text[:80], self.calls)


def cost(model, usage):
    p = PRICES.get(model)
    if not p:
        return None
    return round(usage.get("in", 0) / 1e6 * p[0] + usage.get("out", 0) / 1e6 * p[1], 6)


def _post(url, body, headers, timeout=60, tries=3):
    data = json.dumps(body).encode()
    for i in range(tries):
        req = urllib.request.Request(url, data=data, headers=dict({"Content-Type": "application/json"}, **headers))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")[:400]
            if e.code in (429, 500, 502, 503, 529) and i < tries - 1 and "quota" not in msg and "credit" not in msg:
                time.sleep(2 ** i * 2)
                continue
            raise LLMError("HTTP %s from %s: %s" % (e.code, url.split("?")[0], msg))
        except (urllib.error.URLError, TimeoutError) as e:
            if i < tries - 1:
                time.sleep(2 ** i)
                continue
            raise LLMError("network error %s: %s" % (url.split("?")[0], e))


def _key(name):
    v = os.environ.get(name, "").strip()
    if not v:
        raise LLMError("%s is not set (put it in your environment or .env, never in code)" % name)
    return v


class Chat:
    """Keeps the provider's own message history so tool calls round-trip exactly."""

    def __init__(self, provider=None, model=None, system="", tools=None, max_tokens=1024, json_mode=False, mock=None):
        self.provider = provider or ("mock" if mock else None) or os.environ.get("AI_KIT_PROVIDER", "openai")
        self.model = model or os.environ.get("AI_KIT_MODEL") or DEFAULT_MODEL[self.provider]
        self.system, self.tools, self.max_tokens, self.json_mode = system, tools or [], max_tokens, json_mode
        self.mock = mock          # function(chat, history) -> Turn, for tests
        self.history = []         # provider-native messages
        self.usage = {"in": 0, "out": 0, "calls": 0}

    # ---- public -------------------------------------------------------
    def user(self, text):
        if self.provider == "gemini":
            self.history.append({"role": "user", "parts": [{"text": text}]})
        else:
            self.history.append({"role": "user", "content": text})
        return self._call()

    def tool_results(self, pairs):
        """pairs = [(call_dict, result_string), ...] - all results of one turn go back together."""
        if self.provider == "openai":
            for c, res in pairs:
                self.history.append({"role": "tool", "tool_call_id": c["id"], "content": res})
        elif self.provider == "anthropic":
            self.history.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": c["id"], "content": res} for c, res in pairs]})
        elif self.provider == "gemini":
            self.history.append({"role": "user", "parts": [
                {"functionResponse": {"name": c["name"], "response": {"result": res}}} for c, res in pairs]})
        else:
            self.history.append({"role": "tool", "results": [(c, r) for c, r in pairs]})
        return self._call()

    def cost_usd(self):
        return cost(self.model, self.usage)

    # ---- providers ----------------------------------------------------
    def _call(self):
        t = getattr(self, "_" + self.provider)()
        self.usage["in"] += t.usage.get("in", 0)
        self.usage["out"] += t.usage.get("out", 0)
        self.usage["calls"] += 1
        return t

    def _mock(self):
        if not self.mock:
            raise LLMError("provider mock needs a mock function")
        t = self.mock(self, self.history)
        self.history.append({"role": "assistant", "content": t.text, "calls": t.calls})
        return t

    def _openai(self):
        body = {"model": self.model, "messages": ([{"role": "system", "content": self.system}] if self.system else []) + self.history}
        if self.model.startswith(("gpt-5", "o")):
            body["max_completion_tokens"] = self.max_tokens * 4   # reasoning models spend tokens before the answer
        else:
            body["max_tokens"] = self.max_tokens
        if self.tools:
            body["tools"] = [{"type": "function", "function": t} for t in self.tools]
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        r = _post(ENDPOINT["openai"] + "/chat/completions", body, {"Authorization": "Bearer " + _key("OPENAI_API_KEY")})
        m = r["choices"][0]["message"]
        self.history.append({k: v for k, v in m.items() if k in ("role", "content", "tool_calls")})
        calls = []
        for c in m.get("tool_calls") or []:
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                args = {"_invalid_json": c["function"]["arguments"]}
            calls.append({"id": c["id"], "name": c["function"]["name"], "args": args})
        u = r.get("usage") or {}
        return Turn(m.get("content") or "", calls, {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0)}, r)

    def _anthropic(self):
        body = {"model": self.model, "max_tokens": self.max_tokens * 4, "messages": self.history,
                "output_config": {"effort": os.environ.get("ANTHROPIC_EFFORT", "low")}}
        if self.system:
            body["system"] = self.system + ("\nReply with one JSON object only." if self.json_mode else "")
        if self.tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in self.tools]
        r = _post(ENDPOINT["anthropic"] + "/v1/messages", body,
                  {"x-api-key": _key("ANTHROPIC_API_KEY"), "anthropic-version": ANTHROPIC_VERSION})
        if r.get("stop_reason") == "refusal":
            raise LLMError("model declined (stop_reason=refusal)")
        self.history.append({"role": "assistant", "content": r["content"]})   # thinking blocks go back unchanged
        text = "".join(b.get("text", "") for b in r["content"] if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "args": b.get("input") or {}} for b in r["content"] if b.get("type") == "tool_use"]
        u = r.get("usage") or {}
        return Turn(text, calls, {"in": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0), "out": u.get("output_tokens", 0)}, r)

    def _gemini(self):
        body = {"contents": self.history, "generationConfig": {"maxOutputTokens": self.max_tokens * 4}}
        if self.system:
            body["systemInstruction"] = {"parts": [{"text": self.system}]}
        if self.json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        if self.tools:
            body["tools"] = [{"functionDeclarations": self.tools}]
        url = "%s/models/%s:generateContent" % (ENDPOINT["gemini"], self.model)
        r = _post(url, body, {"x-goog-api-key": _key("GEMINI_API_KEY")})
        cand = (r.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        self.history.append({"role": "model", "parts": parts})
        text = "".join(p.get("text", "") for p in parts if "text" in p and not p.get("thought"))
        calls = [{"id": "g%d" % i, "name": p["functionCall"]["name"], "args": p["functionCall"].get("args") or {}}
                 for i, p in enumerate(parts) if "functionCall" in p]
        u = r.get("usageMetadata") or {}
        return Turn(text, calls, {"in": u.get("promptTokenCount", 0), "out": u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)}, r)


def ask(prompt, system="", json_mode=False, **kw):
    """One-shot helper: returns (text, chat)."""
    c = Chat(system=system, json_mode=json_mode, **kw)
    t = c.user(prompt)
    return t.text, c


def parse_json(text):
    """Models sometimes wrap JSON in ``` fences; take the first {...} block."""
    s = text.strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("{"):]
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j < i:
        raise ValueError("no JSON object in model reply")
    return json.loads(s[i:j + 1])
