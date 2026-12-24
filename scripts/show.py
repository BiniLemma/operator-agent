"""Print a run's threads, end states and repeated messages, for reading a run by eye.

  python scripts/show.py runs/week-1.0-s1 --people sara,kofi,hana     # those threads
  python scripts/show.py runs/week-1.0-s1 --states                     # every team's end state and reason
  python scripts/show.py runs/week-1.0-s1 --repeats                    # messages sent twice to one person
"""
import argparse
import collections
import json
import pathlib
import sqlite3

ap = argparse.ArgumentParser()
ap.add_argument("run")
ap.add_argument("--people", default="")
ap.add_argument("--states", action="store_true")
ap.add_argument("--repeats", action="store_true")
ap.add_argument("--width", type=int, default=400)
a = ap.parse_args()
run = pathlib.Path(a.run)
db = sqlite3.connect(run / "state.db")
db.row_factory = sqlite3.Row
for pid in [x for x in a.people.split(",") if x]:
    r = db.execute("SELECT * FROM people WHERE person_id=?", (pid,)).fetchone()
    print(f"===== {pid}: state={r['state']} followups={r['followups']} replied={r['replied_at']} suppressed={r['suppressed']}")
    for m in db.execute("SELECT at, direction, body FROM messages WHERE person_id=? ORDER BY at, rowid", (pid,)):
        print(f"  {m['at'][5:16]} {m['direction']:3} {' '.join(m['body'].split())[:a.width]}")
if a.states:
    for p in db.execute("SELECT prospect_id, company, state, product, reason FROM prospects ORDER BY state, prospect_id"):
        print(f"{p['state']:16} {p['prospect_id']:16} {p['product'] or '':17} {p['reason']}")
if a.repeats:
    mails = [json.loads(x) for x in open(run / "mail.jsonl", encoding="utf-8")]
    c = collections.Counter((m["to"], m["body"]) for m in mails)
    for (to, body), n in c.items():
        if n > 1:
            print(n, to, " ".join(body.split())[:200])
