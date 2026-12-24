"""Turn a finished sales-week run into the figures RESULTS.md reports, and copy its records into the repository.

  python scripts/report.py runs/sales-week

Writes results/sales-week/figures.json and results/sales-week/figures.md, and copies the run's traces to
traces/sales-week/, its weekly memory to memory/sales-week/, and its mail, results and registry history to
results/sales-week/. Every figure in figures.md is computed here from those files.
"""
import collections
import json
import pathlib
import shutil
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from opagent import clock  # noqa: E402
from opagent.registry import Registry  # noqa: E402

START = "2027-01-04T08:00:00"


def main(run: pathlib.Path):
    db = sqlite3.connect(run / "state.db")
    db.row_factory = sqlite3.Row
    res = json.loads((run / "results.json").read_text(encoding="utf-8"))
    steps = [json.loads(x) for x in open(run / "traces" / "steps.jsonl", encoding="utf-8")]
    mail = [json.loads(x) for x in open(run / "mail.jsonl", encoding="utf-8")]
    reg = Registry.load()

    # cost and context per agent and per simulated day
    per_agent = collections.defaultdict(lambda: {"steps": 0, "context_tokens": 0, "model_calls": 0, "model_tokens": 0, "cost_usd": 0.0})
    per_day = collections.defaultdict(lambda: {"steps": 0, "context_tokens": 0, "model_calls": 0, "cost_usd": 0.0, "messages_sent": 0})
    for s in steps:
        if "context" not in s:
            continue
        a = per_agent[s["agent"]]
        d = per_day[clock.day_index(START, s["at"]) + 1]
        m = s.get("model") or {}
        for x in (a, d):
            x["steps"] += 1
            x["context_tokens"] += s["context"]["total_tokens"]
            x["model_calls"] += 1 if m.get("called") else 0
            x["cost_usd"] += float(m.get("cost_usd") or 0)
        a["model_tokens"] += int(m.get("tokens_in") or 0) + int(m.get("tokens_out") or 0)
    for m in mail:
        per_day[clock.day_index(START, m["at"]) + 1]["messages_sent"] += 1
    budgets = collections.defaultdict(list)
    for s in steps:
        if "context" in s:
            budgets[s["agent"]].append(s["context"]["total_tokens"])
    ctx_sizes = {a: {"steps": len(v), "median": sorted(v)[len(v) // 2], "max": max(v),
                     "budget": reg.agents[a]["context_recipe"]["budget_tokens"]} for a, v in budgets.items()}

    # claims and their evidence
    claims = collections.Counter()
    for r in db.execute("SELECT claims FROM outbox WHERE state='sent'"):
        for c in json.loads(r["claims"] or "[]"):
            claims[c] += 1
    claim_rows = [{"claim": c, "times_sent": n, "text": reg.claim(c)["text"], "evidence": reg.claim(c)["evidence"]["url"]}
                  for c, n in sorted(claims.items())]

    # end state per prospect team
    ends = [dict(r) for r in db.execute("SELECT prospect_id, company, state, product, reason FROM prospects ORDER BY state, prospect_id")]
    # products used
    products = collections.Counter(r["product"] for r in db.execute("SELECT product FROM outbox WHERE state='sent'"))
    # approvals
    approvals = collections.Counter(f"{r['kind']}:{r['state']}" for r in db.execute("SELECT kind, state FROM approvals"))
    # learning
    lead = {r["key"]: json.loads(r["value"]) for r in db.execute(
        "SELECT key, value FROM memory WHERE scope='work' AND subject='lead' AND replaced_by IS NULL")}
    plan = json.loads(db.execute("SELECT v FROM kv WHERE k='plan'").fetchone()["v"])
    owner_notes = [dict(r) for r in db.execute("SELECT at, kind, text FROM owner_notes ORDER BY id")]
    orders = [dict(r) for r in db.execute("SELECT order_id, prospect_id, state, submitted_at, approval_id FROM orders")]
    calls = [dict(r) for r in db.execute("SELECT person_id, prospect_id, slot, booked_at, qualified FROM calls ORDER BY slot")]
    refused = [dict(r) for r in db.execute("SELECT intent_id, kind, reason FROM outbox WHERE state='refused'")]
    weekly_goal = []
    for w in range(4):
        end = clock.add(START, days=7 * (w + 1))
        weekly_goal.append({"week": w + 1, "qualified_calls_by_end": len({c["prospect_id"] for c in calls
                                                                          if c["qualified"] and c["booked_at"] < end}),
                            "target_straight_line": round(6 * (w + 1) / 4, 1)})
    fig = {"run": run.name, "design": res["design"], "seed": res["seed"], "goal": res["goal"], "weekly_goal": weekly_goal,
           "messages": res["messages"], "approvals": dict(approvals), "people": res["people"], "end_states": res["end_states"],
           "checks": res["checks"], "claims": claim_rows, "products_in_messages": dict(products),
           "per_agent": per_agent, "per_day": dict(sorted(per_day.items())), "context_sizes": ctx_sizes,
           "forecasts_and_scores": lead, "plan": plan, "owner_notes": owner_notes, "orders": orders, "calls": calls,
           "refused": refused, "registry_changes": res["registry_changes"], "end_state_by_team": ends}
    out = ROOT / "results" / "sales-week"
    out.mkdir(parents=True, exist_ok=True)
    (out / "figures.json").write_text(json.dumps(fig, indent=1, default=str), encoding="utf-8")
    for f in ("results.json", "mail.jsonl", "registry-history.json"):
        shutil.copy(run / f, out / f)
    shutil.rmtree(ROOT / "traces" / "sales-week", ignore_errors=True)
    shutil.copytree(run / "traces", ROOT / "traces" / "sales-week")
    shutil.rmtree(ROOT / "memory" / "sales-week", ignore_errors=True)
    shutil.copytree(run / "memory", ROOT / "memory" / "sales-week")
    print(json.dumps({k: fig[k] for k in ("goal", "weekly_goal", "approvals", "end_states", "context_sizes", "plan",
                                          "products_in_messages")}, indent=1, default=str))
    print("per_agent", json.dumps(per_agent, default=str))
    print("forecasts", json.dumps(lead, default=str)[:1500])


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]))
