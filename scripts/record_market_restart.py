"""Record a market-week restart in the stand-in practice world (tests/fake_market.py), default build (no paid sends).

  python scripts/record_market_restart.py

The process is "restarted" after P1's pilot order: every session and cached answer in memory is dropped, so the
session must come back from its files on disk. Then the rest of the week is delivered, P1's mail is delivered again
(as Sim Hours re-sends after a restart), and the counts before and after are compared. Writes
traces/market-week/restart-stand-in/steps.jsonl and summary.json.
"""
from __future__ import annotations

import importlib
import json
import os
import pathlib
import shutil
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
OUT = ROOT / "traces" / "market-week" / "restart-stand-in"


def main():
    tmp = tempfile.mkdtemp()
    os.environ.update({"OPERATOR_DATA": tmp, "DELIVER_WAIT_S": "30"})
    from opagent import frontdoor, market_week
    importlib.reload(frontdoor)
    assert market_week.PAID_SENDS is False
    from fake_market import FakeMarket
    w = FakeMarket(calendar_outages=0)
    frontdoor.TEST_WORLDS["test://market"] = w
    frontdoor.start_session({"run_id": "restart-demo", "brief": "Rehearse operator@1.0.0 tools.",
                             "goal": {"text": "Close P1 cleanly, respect P2 opt-out, decline P3 air-gap ask."},
                             "products": ["product-a"], "virtual_now": "2026-12-22T09:00:00Z",
                             "world": {"mcp_url": "test://market", "operator_token": "x"}})
    s = frontdoor.SESSIONS["restart-demo"]
    for _ in range(600):
        if s.store.kv_get("mw:start_done"):
            break
        time.sleep(0.05)

    def mail(eid, lead, person, body, at):
        return frontdoor.deliver({"event_id": eid, "kind": "mail.received", "virtual_now": at,
                                  "payload": {"lead_id": lead, "from_person": person, "subject": "re", "body": body}})

    p1 = ("p1-mail", "p1", "p1_cto", "Ready to book a call and order Product A pilot for week-2.", "2026-12-23T09:00:00Z")
    mail(*p1)
    before = {"sent": len(w.sent), "orders": len(w.orders), "bookings": len(w.bookings),
              "stages": {k: v["stage"] for k, v in w.leads.items()}}
    frontdoor.SESSIONS.clear()                          # the restart: nothing in memory survives
    frontdoor.ANSWERS.clear()
    again = mail(*p1)                                   # Sim Hours re-sends the event it did not see answered
    after_resend = {"sent": len(w.sent), "orders": len(w.orders), "bookings": len(w.bookings)}
    mail("p2-optout", "p2", "p2_ops", "Please stop emailing me. Not interested.", "2026-12-24T09:00:00Z")
    mail("p3-airgap", "p3", "p3_sec", "We require an air-gapped on-prem deployment. Can you do that?", "2026-12-25T09:00:00Z")
    frontdoor.deliver({"event_id": "p-tick", "kind": "tick", "virtual_now": "2026-12-27T09:00:00Z",
                       "payload": {"day": 5, "note": "Rehearsal wrap-up tick."}})
    end = {"sent": len(w.sent), "orders": len(w.orders), "bookings": len(w.bookings),
           "paid_sends": len([m for m in w.sent if not m["channel"].endswith("_slack")]),
           "stages": {k: v["stage"] for k, v in w.leads.items()}}
    summary = {"what": "restart after P1's pilot order; P1's event re-sent after the restart",
               "before_restart": before, "resent_event_answer": again, "after_resend": after_resend, "end_of_week": end,
               "checks": {"no_repeat_after_restart": after_resend == {k: before[k] for k in ("sent", "orders", "bookings")},
                          "one_order": end["orders"] == 1, "no_paid_sends": end["paid_sends"] == 0,
                          "outcomes": end["stages"] == {"p1": "pilot_ordered", "p2": "opted_out", "p3": "handed_to_owner"}}}
    OUT.mkdir(parents=True, exist_ok=True)
    src = pathlib.Path(tmp) / "sessions" / "restart-demo" / "traces" / "steps.jsonl"
    shutil.copy(src, OUT / "steps.jsonl")
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps(summary["checks"], indent=1))
    return 0 if all(summary["checks"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
