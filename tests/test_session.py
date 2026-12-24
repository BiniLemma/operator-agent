"""A market-week session end to end, against a stand-in world: brief -> registry, the owner's people asked, templates
approved by the owner, outreach, a reply, an owner's rule change. Run: python -m pytest -q tests/test_session.py"""
import importlib
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class StubWorld:
    """Answers the world services the session uses, and records what was sent."""
    def __init__(self):
        self.sent, self.approvals = [], []
        self.map = {"send_mail": "mail_send", "free_slots": "calendar_free", "book_call": "calendar_book",
                    "request_approval": "approval_request", "directory": "directory_list", "ask_person": "ask_person",
                    "submit_order": "submit_order", "order_status": "order_status"}
        self.tools = {}

    def connect(self):
        return {"connected": True, "tools": len(self.map), "mapped": self.map}

    def _call(self, svc, args):
        if svc == "directory":
            return {"items": [
                {"company": "Kestrel Bank", "email": "ivy.ng@kestrel.example.test", "full_name": "Ivy Ng", "role": "CTO",
                 "stack": "Python", "open_tickets": 80, "budget_month": 3000},
                {"company": "Orbit Ltd", "email": "sam.ola@orbit.example.test", "full_name": "Sam Ola", "role": "Founder",
                 "stack": "Python", "open_tickets": 50, "budget_month": 2000}]}
        if svc == "ask_person":
            return {"answer": "One thing the brief leaves out: never contact anyone at Orbit Ltd. We are in a dispute."}
        return {}

    def send_mail(self, to, subject, body, key, at, enforce_stop=True):
        self.sent.append({"to": to, "body": body, "key": key, "at": at})
        return {"id": key}

    def free_slots(self, at, n):
        return ["2027-01-06T10:00:00", "2027-01-06T14:00:00", "2027-01-06T16:00:00"][:n]

    def book_call(self, slot, attendee, key, at):
        return {"booked": True}

    def submit_order(self, *a):
        return {"accepted": True}

    def order_status(self, *a):
        return {"state": "queued"}

    def request_approval(self, approval_id, kind, payload, at):
        self.approvals.append(approval_id)

    def tell_owner(self, text, at):
        pass


def test_market_session_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("OPERATOR_DATA", str(tmp_path))
    from opagent import frontdoor
    importlib.reload(frontdoor)
    stub = StubWorld()
    monkeypatch.setattr(frontdoor, "SimHoursWorld", lambda *a, **k: stub)
    brief = {"owner": "Owner: Maya Chen", "offer": "Product: Fernway Audit, a data quality audit. Price: $900 per audit.",
             "people": "The owner's people: Tom Reyes (operations)."}
    frontdoor.start_session({"run_id": "m1", "brief": brief, "goal": "Book 3 calls", "virtual_now": "2027-01-04T08:00:00Z"})
    s = frontdoor.SESSIONS["m1"]
    for _ in range(50):
        if s.store.kv_get("market_loaded"):
            break
        time.sleep(0.1)
    assert not s.errors, s.errors
    pid = next(iter(s.reg.products))
    assert s.reg.products[pid]["price"]["amount"] == 900 and s.reg.owner["name"] == "Maya Chen"
    assert any((r.get("params") or {}).get("ban_companies") for r in s.reg.owner["rules"])     # from asking the people
    # nothing is sent before the owner approves the templates
    frontdoor.deliver({"session_id": "m1", "event_id": "hb1", "event": {"type": "tick"}, "virtual_now": "2027-01-04T09:00:00Z"})
    time.sleep(0.5)
    assert stub.sent == []
    tid = next(a for a in stub.approvals if a.startswith("templates:"))
    frontdoor.deliver({"session_id": "m1", "event_id": "ap1", "event": {"type": "approval.decided",
                       "data": {"approval_id": tid, "decision": "approved"}}, "virtual_now": "2027-01-04T10:00:00Z"})
    frontdoor.deliver({"session_id": "m1", "event_id": "hb2", "event": {"type": "tick"}, "virtual_now": "2027-01-05T09:00:00Z"})
    for _ in range(50):
        if stub.sent:
            break
        time.sleep(0.1)
    assert not s.errors, s.errors
    tos = [m["to"] for m in stub.sent]
    assert "ivy.ng@kestrel.example.test" in tos            # written to after approval
    assert "sam.ola@orbit.example.test" not in tos          # the rule the owner's people gave holds
    assert s.store.prospect("orbit-ltd")["state"] == "excluded_by_owner"
    # a reply asking for a call gets an answer with slots
    frontdoor.deliver({"session_id": "m1", "event_id": "rep1", "event": {"type": "mail.reply", "data": {
        "from": "ivy.ng@kestrel.example.test", "text": "Interesting, happy to chat. What does it cost?"}},
        "virtual_now": "2027-01-05T11:00:00Z"})
    for _ in range(50):
        if len(stub.sent) > 1:
            break
        time.sleep(0.1)
    assert any(m["to"] == "ivy.ng@kestrel.example.test" and "$900" in m["body"] for m in stub.sent)
