#!/usr/bin/env python3
"""Score the agent on 10 messages: right tools, no invented numbers, right ticket, one ticket only.
    python3 eval_agent.py --out runs/claude --provider anthropic --model claude-haiku-5-5
"""
import argparse, html, json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from agent.agent import run_agent, Tools   # noqa: E402


def grade(case, r):
    why, called = [], [s["tool"] for s in r["trace"]]
    for t in case["tools"]:
        if t not in called:
            why.append("did not call %s" % t)
    for t in case.get("not_tools", []):
        if t in called:
            why.append("called %s without reason" % t)
    if len(r["tickets"]) != 1:
        why.append("%d tickets" % len(r["tickets"]))
    tk = r["tickets"][0] if r["tickets"] else {}
    if tk and tk["category"] != case["category"]:
        why.append("ticket %s, want %s" % (tk["category"], case["category"]))
    if case.get("order_id") and tk and tk.get("order_id", "").upper() != case["order_id"]:
        why.append("ticket order_id %r" % tk.get("order_id"))
    for s in r["trace"]:
        if s["tool"] == "score_lead":
            for k, v in case.get("score_args", {}).items():
                if float(s["args"].get(k) or 0) != float(v):
                    why.append("score_lead %s=%s, message says %s" % (k, s["args"].get(k), v))
            if case.get("tier") and s["result"].get("tier") != case["tier"]:
                why.append("tier %s" % s["result"].get("tier"))
    rep = r["reply"].lower()
    for w in case.get("reply_has", []):
        if w not in rep:
            why.append("reply lacks %r" % w)
    for w in case.get("reply_not", []):
        if w in rep:
            why.append("reply invents %r" % w)
    if r["flags"]:
        why += r["flags"]
    return not why, why


def run(cases, out, provider=None, model=None, mock=None):
    rows, cost, t0 = [], 0.0, time.time()
    for c in cases:
        r = run_agent(c["msg"], provider=provider, model=model, mock=mock, tools=Tools())
        ok, why = grade(c, r)
        cost += r["cost_usd"] or 0
        rows.append({"msg": c["msg"], "pass": ok, "why": why, "calls": ["%s(%s)" % (s["tool"], json.dumps(s["args"])) for s in r["trace"]],
                     "ticket": r["tickets"][0] if r["tickets"] else None, "reply": r["reply"], "usage": r["usage"], "model": r["model"]})
    res = {"model": rows[0]["model"] if rows else None, "passed": sum(x["pass"] for x in rows), "total": len(rows), "cost_usd": round(cost, 6),
           "secs": round(time.time() - t0, 1), "at": time.strftime("%Y-%m-%d %H:%MZ", time.gmtime()), "rows": rows}
    os.makedirs(out, exist_ok=True)
    json.dump(res, open(os.path.join(out, "agent_eval.json"), "w"), indent=1)
    md = ["| # | Message | Result | Tool calls | Ticket |", "|---|---|---|---|---|"]
    for i, x in enumerate(rows, 1):
        md.append("| %d | %s | %s | %s | %s |" % (i, x["msg"][:70], "PASS" if x["pass"] else "FAIL: " + "; ".join(x["why"]),
                                                "<br>".join(x["calls"]).replace("|", "/"), x["ticket"] and "%s/%s" % (x["ticket"]["category"], x["ticket"]["priority"])))
    md.append("\n**%d/%d pass** · model %s · $%.4f for all %d · %.1f s" % (res["passed"], res["total"], res["model"], cost, len(rows), res["secs"]))
    open(os.path.join(out, "agent_eval.md"), "w").write("\n".join(md) + "\n")
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--provider")
    ap.add_argument("--model")
    a = ap.parse_args()
    r = run(json.load(open(os.path.join(HERE, "cases.json"))), a.out, a.provider, a.model)
    print(open(os.path.join(a.out, "agent_eval.md")).read())
    sys.exit(0 if r["passed"] == r["total"] else 1)
