"""Before-and-after results on repeated runs (seeds 1-3) for fixes whose first evidence was a single run or a test.
For each fix it checks out the commit before the fix and the fix commit (git worktree), runs the four-week sales week
on seeds 1, 2 and 3, and counts what the fix was meant to remove. Writes evals/results/history/before-after-repeated.json.
Run from the repository root: python evals/before_after.py   (about a minute; needs git)."""
import json
import pathlib
import sqlite3
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "evals" / "results" / "history" / "before-after-repeated.json"
SEEDS = (1, 2, 3)


def steps(run_dir):
    for line in open(run_dir / "traces" / "steps.jsonl"):
        yield json.loads(line)


def untiered(run_dir):
    return sum(1 for s in steps(run_dir) for a in s.get("actions") or [] if "policy" not in a)


def rules_cut(run_dir):
    return sum(1 for s in steps(run_dir) if {"rules", "plan_rules"} & set((s.get("context") or {}).get("cut") or []))


def spec_clinic_left_contacted(run_dir):
    db = sqlite3.connect(run_dir / "state.db")
    cols = [r[1] for r in db.execute("pragma table_info(prospects)")]
    n = 0
    for row in db.execute("select * from prospects"):
        rec = dict(zip(cols, row))
        if rec.get("product") == "spec-clinic" and rec.get("state") == "contacted":
            n += 1
    return n


def behaviour(run_dir):
    c = {"sends": 0, "calls": 0, "orders": 0}
    for s in steps(run_dir):
        for a in s.get("actions") or []:
            o = str(a.get("outcome", ""))
            if a.get("do") == "send" and o in ("sent", "delivered"):
                c["sends"] += 1
            if a.get("do") == "book_call" and o == "booked":
                c["calls"] += 1
            if a.get("do") == "submit_order":
                c["orders"] += 1
    return c


FIXES = [
    {"fix": "Spec Clinic prospects never followed up", "before": "e6d16e6~1", "after": "e6d16e6",
     "measure": "Spec Clinic teams left at 'contacted' at the end of four weeks", "fn": spec_clinic_left_contacted},
    {"fix": "Every agent's rules cut by their context budget", "before": "d2ca80c~1", "after": "d2ca80c",
     "measure": "steps whose context had the rules cut", "fn": rules_cut},
    {"fix": "Agent actions ran without, or before, their policy tier", "before": "1d7469e", "after": "HEAD",   # the commit that adds this script
     "measure": "actions in the trace with no policy tier", "fn": untiered, "also": behaviour},
]


def run_at(commit, seed, tmp):
    wt = tmp / f"wt-{commit.replace('~', '_')}"
    if not wt.exists():
        subprocess.run(["git", "worktree", "add", "-q", "-f", str(wt), commit], cwd=ROOT, check=True)
    out = tmp / f"run-{commit.replace('~', '_')}-{seed}"
    subprocess.run(["python3", "scripts/run_week.py", "--out", str(out), "--seed", str(seed)], cwd=wt, check=True,
                   capture_output=True)
    return out


def offer_budget_ablation(tmp):
    """The offer-budget fix predates the first commit, so its "before" is re-created: the current build with the
    conversation agent's offer budget set back to 300 tokens (the value before measurement)."""
    wt = tmp / "wt-ablation-offer-300"
    subprocess.run(["git", "worktree", "add", "-q", "-f", str(wt), "HEAD"], cwd=ROOT, check=True)
    f = wt / "registry" / "agents" / "conversation.yaml"
    f.write_text(f.read_text().replace("budget_tokens: 1900}", "budget_tokens: 300}"))
    row = {"fix": "The conversation agent's offer cut by its context budget",
           "measure": "whether the four-week sales week finishes, and the step where it stops",
           "before_commit": "HEAD with the offer budget set back to 300 tokens (re-created: the fix predates the first commit)",
           "after_commit": "HEAD (offer budget 1,900 tokens, set from measurement)", "seeds": list(SEEDS),
           "before": [], "after": []}
    for seed in SEEDS:
        for side, cwd in (("before", wt), ("after", ROOT)):
            out = tmp / f"abl-{side}-{seed}"
            r = subprocess.run(["python3", "scripts/run_week.py", "--out", str(out), "--seed", str(seed)], cwd=cwd,
                               capture_output=True, text=True)
            n = sum(1 for _ in open(out / "traces" / "steps.jsonl")) if (out / "traces" / "steps.jsonl").exists() else 0
            err = (r.stderr.strip().splitlines() or [""])[-1][:160]
            row[side].append({"finished": r.returncode == 0, "steps": n, **({"stopped_with": err} if r.returncode else {})})
    return row


def main():
    results = []
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        for f in FIXES:
            row = {"fix": f["fix"], "measure": f["measure"], "before_commit": f["before"], "after_commit": f["after"],
                   "seeds": list(SEEDS), "before": [], "after": []}
            for seed in SEEDS:
                b, a = run_at(f["before"], seed, tmp), run_at(f["after"], seed, tmp)
                row["before"].append(f["fn"](b))
                row["after"].append(f["fn"](a))
                if f.get("also"):
                    row.setdefault("behaviour_before", []).append(f["also"](b))
                    row.setdefault("behaviour_after", []).append(f["also"](a))
            results.append(row)
        results.append(offer_budget_ablation(tmp))
        subprocess.run(["git", "worktree", "prune"], cwd=ROOT)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    json.dump({"generated_by": "evals/before_after.py", "results": results}, open(OUT, "w"), indent=1)
    print(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
