#!/usr/bin/env python3
"""Offline tests: python3 test_agent.py  (scripted stand-in model; no key, no network)"""
import json, os, re, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from common.llm import Turn                         # noqa: E402
from agent.agent import Tools, run_agent            # noqa: E402
from agent import eval_agent as E                   # noqa: E402

PASS, FAIL = [], []


def check(name, cond, info=""):
    (PASS if cond else FAIL).append(name)
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else "  " + str(info)[:300]))


def scripted(chat, history):
    """Plays a well-behaved model: lookup -> (score) -> one ticket -> reply."""
    msg = history[0]["content"]
    done = [c["name"] for h in history if h.get("role") == "assistant" for c in h.get("calls", [])]
    results = [r for h in history if h.get("role") == "tool" for _, r in h["results"]]
    oid = re.search(r"\bA\d{4}\b", msg)
    low = msg.lower()
    if oid and "lookup_order" not in done:
        return Turn(calls=[{"id": "c1", "name": "lookup_order", "args": {"order_id": oid.group(0)}}])
    if re.search(r"wholesale|cafes|stock", low) and "score_lead" not in done:
        b = re.search(r"\$([\d,]+)", msg); n = re.search(r"(\d+) cafes", msg); w = re.search(r"(\d+) weeks", msg)
        return Turn(calls=[{"id": "c2", "name": "score_lead", "args": {"budget_usd": float(b.group(1).replace(",", "")) if b else 0,
                                                                     "timeline_days": int(w.group(1)) * 7 if w else 0, "locations": int(n.group(1)) if n else 0}}])
    if "create_ticket" not in done:
        cat = ("spam" if "seo" in low else "refund" if "refund" in low else "lead" if "score_lead" in done else
               "order_status" if oid else "support")
        return Turn(calls=[{"id": "c3", "name": "create_ticket", "args": {"category": cat, "priority": "normal", "summary": msg[:80], "order_id": oid.group(0) if oid else ""}}])
    st = json.loads(results[0]).get("status", "") if results and oid else ""
    return Turn(text="Thanks! Your order is %s." % st if st else "Thanks - we have your message.")


tmp = tempfile.mkdtemp()
T = Tools(tickets_path=os.path.join(tmp, "t.jsonl"))
check("lookup_order finds A1001 (shipped)", T.lookup_order("a1001")["status"] == "shipped")
check("lookup_order unknown id -> found False (no invented status)", T.lookup_order("A9999") == {"found": False, "order_id": "A9999"})
check("score_lead computed by code: 3000/14d/4 -> hot", T.score_lead(3000, 14, 4)["tier"] == "hot")
check("score_lead with nothing stated -> cold, score 0", T.score_lead(0, 0, 0) == {"score": 0, "tier": "cold", "inputs": {"budget_usd": 0.0, "timeline_days": 0.0, "locations": 0.0}})
check("unknown tool -> error result, no crash", "error" in T.run("delete_everything", {}))
check("bad category -> error result", "error" in T.run("create_ticket", {"category": "vip", "priority": "high", "summary": "x", "order_id": ""}))
check("missing args -> error result", "error" in T.run("score_lead", {"budget_usd": 5}))

cases = json.load(open(os.path.join(HERE, "cases.json")))
r = run_agent(cases[0]["msg"], provider="mock", mock=scripted, tools=Tools())
ok, why = E.grade(cases[0], r)
check("loop: lookup -> ticket -> reply, grader passes", ok and [s["tool"] for s in r["trace"]] == ["lookup_order", "create_ticket"], (why, r["trace"]))

loop = lambda chat, h: Turn(calls=[{"id": "x", "name": "lookup_order", "args": {"order_id": "A1001"}}])
r = run_agent("where is A1001", provider="mock", mock=loop, tools=Tools())
check("guard: a model that never stops is cut at 6 turns and flagged", any("stopped" in f for f in r["flags"]) and len(r["trace"]) == 5, r["flags"])

two = {"n": 0}
def twice(chat, h):
    two["n"] += 1
    if two["n"] <= 2:
        return Turn(calls=[{"id": "t%d" % two["n"], "name": "create_ticket", "args": {"category": "support", "priority": "high", "summary": "s", "order_id": ""}}])
    return Turn(text="done")
r = run_agent("help", provider="mock", mock=twice, tools=Tools())
check("planted: 2 tickets -> flagged and grader FAILS", not E.grade({"tools": ["create_ticket"], "category": "support"}, r)[0] and "2 tickets" in " ".join(r["flags"]))
fake = {"trace": [{"tool": "score_lead", "args": {"budget_usd": 5000, "timeline_days": 0, "locations": 0}, "result": {"tier": "warm"}},
                  {"tool": "create_ticket", "args": {}, "result": {}}],
        "tickets": [{"category": "lead", "order_id": ""}], "reply": "", "flags": []}
check("planted: invented budget -> grader FAILS", not E.grade(cases[4], fake)[0])

res = E.run(cases, os.path.join(tmp, "ev"), provider="mock", mock=scripted)
check("eval: 10 cases with the scripted stand-in -> 10/10 and files written", res["passed"] == 10 and os.path.exists(os.path.join(tmp, "ev", "agent_eval.md")),
      [x["why"] for x in res["rows"] if not x["pass"]])

print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
sys.exit(1 if FAIL else 0)
