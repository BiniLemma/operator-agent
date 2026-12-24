"""Measure what splitting the work across agents does to context size, from a run's traces.

For every agent step in the run, compare the tokens that actually entered that agent's context (recorded in the trace)
with what a single agent would have had to see at the same moment to make every kind of decision the system makes:
every prospect's record, every thread so far, every product entry in full, and every rule.

  python scripts/measure_split.py runs/sales-week     # writes results/sales-week/split.json
"""
import collections
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from opagent.context import tokens  # noqa: E402
from opagent.registry import Registry  # noqa: E402


def main(run: pathlib.Path):
    db = sqlite3.connect(run / "state.db")
    db.row_factory = sqlite3.Row
    reg = Registry.load()
    steps = [json.loads(x) for x in open(run / "traces" / "steps.jsonl", encoding="utf-8") if '"context"' in x]
    msgs = [dict(r) for r in db.execute("SELECT person_id, direction, body, at FROM messages ORDER BY at")]
    prospects = [dict(r) for r in db.execute("SELECT prospect_id, company, data FROM prospects")]
    fixed = tokens({"products": reg.products, "rules": reg.owner["rules"], "prospects": prospects})
    rows = []
    for s in steps:
        history = [m for m in msgs if m["at"] <= s["at"]]
        single = fixed + tokens(history)
        rows.append({"at": s["at"], "agent": s["agent"], "actual": s["context"]["total_tokens"], "single_agent": single})
    by_agent = collections.defaultdict(list)
    for r in rows:
        by_agent[r["agent"]].append(r)
    out = {"steps": len(rows),
           "actual_median": sorted(r["actual"] for r in rows)[len(rows) // 2],
           "single_agent_median": sorted(r["single_agent"] for r in rows)[len(rows) // 2],
           "single_agent_at_end": rows[-1]["single_agent"], "single_agent_at_start": rows[0]["single_agent"],
           "actual_max": max(r["actual"] for r in rows),
           "by_agent": {a: {"steps": len(v), "actual_median": sorted(x["actual"] for x in v)[len(v) // 2],
                            "single_agent_median": sorted(x["single_agent"] for x in v)[len(v) // 2]} for a, v in by_agent.items()},
           "total_actual": sum(r["actual"] for r in rows), "total_single_agent": sum(r["single_agent"] for r in rows)}
    dest = ROOT / "results" / run.name
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "split.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]))
