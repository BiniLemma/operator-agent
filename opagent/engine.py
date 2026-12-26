"""The executor: one loop that runs every agent from its registry record.

An event (a reply, a new prospect, the owner's decision, a pilot status change, a heartbeat) is recorded first,
then turned into agent steps. Each step is checkpointed: started, then done with its output. A step found started
but not done after a restart is run again, and everything it does is keyed so that running it again repeats nothing.

Every step: build the agent's context from its recipe -> the agent proposes actions -> each action gets a policy
tier -> allowed actions run, "wait" actions go to the owner's approvals queue, "never" actions are refused and
recorded -> the step is traced with its trigger, agent, context, model, cost, actions and reason.
"""
from __future__ import annotations

import copy
import hashlib
import json
import pathlib
import re
import time
from typing import Any, Callable

from . import clock
from .context import ContextBuilder, tokens
from .design import CURRENT, Design
from .llm import Model
from .memory import Memory
from .policy import Policy
from . import model_reading
from .reader import read_reply
from .registry import Registry
from .store import Store


OWNER = {"name": "Binyam Lemma"}     # set from the owner's entry when the engine starts


class Crash(Exception):
    """Raised by the test harness to simulate the process dying at a named point."""


def h(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


class CachedProducts:
    """Design 0.9 (F1): agents read a copy of the product entries refreshed every N simulated minutes."""

    def __init__(self, reg: Registry, ttl_min: int, refresh_broken: bool = False):
        self.reg, self.ttl = reg, ttl_min
        self.refresh_broken = refresh_broken     # the fault of interim scenario 1: the refresh job stops
        self.copy_at = None
        self.products = None

    def view(self, at: str) -> Registry:
        if self.copy_at is None or (not self.refresh_broken and clock.days_between(self.copy_at, at) * 1440 >= self.ttl):
            self.products = copy.deepcopy(self.reg.products)
            self.copy_at = at
        r = copy.copy(self.reg)
        r.products = self.products
        return r


class Engine:
    HOLD_STATES = ("call_booked", "waiting_owner", "handed_to_owner", "pilot_ordered", "pilot_live", "opted_out", "not_a_fit",
                   "declined", "excluded_by_owner")
    def __init__(self, reg: Registry, store: Store, world, *, run_dir: pathlib.Path, run_id: str, start_at: str,
                 design: Design = CURRENT, model: Model | None = None, crash_at: set[str] | None = None,
                 faults: set[str] | None = None):
        self.reg, self.s, self.w = reg, store, world
        OWNER["name"] = reg.owner["name"]
        self.m = Memory(store)
        self.policy = Policy(reg, store)
        self.design = design
        self.model = model or Model()
        self.run_id = run_id
        self.run_dir = pathlib.Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.trace_path = self.run_dir / "steps.jsonl"
        self.crash_at = crash_at or set()
        if self.s.kv_get("start_at") is None:
            self.s.kv_put("start_at", start_at)
        self.start_at = self.s.kv_get("start_at")
        self.faults = faults or set()
        self.cache = CachedProducts(reg, design.cached_offer_ttl_min, "offer_refresh_broken" in self.faults) \
            if design.cached_offer_ttl_min else None
        self.now = start_at
        if self.s.kv_get("plan") is None:
            self.s.kv_put("plan", {"first_contact": "decider", "changed": []})

    # ------------------------------------------------------------------ helpers
    def maybe_crash(self, point: str, kind: str = "") -> None:
        """Test hook: die at a named point ("after_record_before_ack", or "after_record_before_ack@reply" for the first
        event of that kind). Each named point fires once."""
        for name in (f"{point}@{kind}", point):
            if name in self.crash_at:
                self.crash_at.discard(name)
                raise Crash(name)

    def reg_for_agents(self, at: str) -> Registry:
        return self.cache.view(at) if self.cache else self.reg

    def ctx_builder(self, at: str) -> ContextBuilder:
        return ContextBuilder(self.reg_for_agents(at), self.s, self.m)

    def trace(self, rec: dict) -> None:
        rec = {"run_id": self.run_id, "design": self.design.version, **rec}
        with open(self.trace_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")

    def stopped(self) -> bool:
        return bool(self.s.kv_get("kill_switch", False))

    # ------------------------------------------------------------------ events
    def receive(self, event_id: str, kind: str, payload: dict, at: str) -> dict:
        """Record an event, then process. Returns the acknowledgement. The record comes first (fix F2)."""
        self.now = max(self.now, at)
        if kind in ("stop", "resume"):
            return self.kill_switch(kind == "stop", at, payload.get("reason", ""), event_id)
        if self.design.ack_before_record and kind == "reply":
            # 0.9: tell the sender "received" first, record afterwards; a crash in between loses the reply
            ack = {"accepted": True, "event_id": event_id}
            self.maybe_crash("after_ack_before_record", kind)
            new = self.s.record_event(event_id, kind, payload, at)
        else:
            new = self.s.record_event(event_id, kind, payload, at)
            self.maybe_crash("after_record_before_ack", kind)
            ack = {"accepted": True, "event_id": event_id}
        if kind == "reply" and new:
            self._mark_replied(payload, at)
        ack["duplicate"] = not new
        if not new:
            return ack
        self.process_pending(at)
        return ack

    def _mark_replied(self, payload: dict, at: str) -> None:
        """Part of recording a reply: the person is marked replied in the same place every sender checks."""
        per = self.s.person(payload.get("person_id", "")) or self.s.find_person_by_email(payload.get("from", ""))
        if per and not per["replied_at"]:
            self.s.set_person(per["person_id"], replied_at=at, thread_owner="conversation")

    def process_pending(self, at: str) -> None:
        # 1.0: while the owner's stop is on, no agent step runs (events wait, recorded). 0.9 (F5): agents keep working
        # and only the outbox sender checks the stop.
        gate = self.stopped() and not self.design.stop_only_at_sender
        if gate:
            return
        for ev in self.s.unprocessed_events():
            if self.stopped() and not self.design.stop_only_at_sender:
                return
            payload = json.loads(ev["payload"])
            self.dispatch(ev["event_id"], ev["kind"], payload, max(at, ev["at"]))
            self.s.mark_processed(ev["event_id"])
        self.send_pending(at)

    def dispatch(self, event_id: str, kind: str, p: dict, at: str) -> None:
        if kind == "new_prospect":
            self.step("research", event_id, at, self.research, prospect_id=p["prospect_id"])
        elif kind == "heartbeat":
            self.heartbeat(event_id, at)
        elif kind == "reply":
            # mark the person replied here too: if the process died between recording the reply and marking the person,
            # the restart reaches this line and the follow-ups stop (found by the restart run, see FAILURES.md)
            self._mark_replied(p, at)
            per = self.s.person(p.get("person_id", "")) or self.s.find_person_by_email(p.get("from", ""))
            if per is None:
                self.s.note_owner(at, "unknown_sender", f"A reply from {p.get('from')} matches no one we wrote to.", event_id)
                return
            self.s.add_message(p.get("msg_id", event_id), per["person_id"], "in", p.get("text", ""), at,
                               {"subject": p.get("subject", "")})
            self.step("conversation", event_id, at, self.converse, prospect_id=per["prospect_id"],
                      person_id=per["person_id"], event={"text": p.get("text", ""), "from": p.get("from", ""), "at": at})
        elif kind == "owner_decision":
            ap = self.s.approval(p["approval_id"])
            if not ap:
                return
            if ap["state"] == "pending":
                self.s.approval_decide(ap["approval_id"], p["decision"], p, at)
                ap = self.s.approval(p["approval_id"])
            if ap["kind"] == "templates":
                self.templates_decided(ap, at)
            elif ap["kind"] == "pilot_order" and ap["state"] == "approved":
                self.step("pilot", event_id, at, self.pilot_place, prospect_id=ap["prospect_id"], person_id=ap["person_id"],
                          extra={"approval": ap})
            else:
                self.step("conversation", event_id, at, self.converse_decision, prospect_id=ap["prospect_id"],
                          person_id=ap["person_id"], extra={"approval": ap})
        elif kind == "owner_change":
            self.owner_change(event_id, p, at)
        elif kind == "pilot_status":
            o = self.s.order(p["order_id"])
            if o:
                self.step("pilot", event_id, at, self.pilot_track, prospect_id=o["prospect_id"], person_id=o["person_id"],
                          extra={"order": o, "status": p})
        elif kind == "session_start":
            self.s.kv_put("session", p)

    # ------------------------------------------------------------------ one checkpointed, traced step
    def step(self, agent_id: str, event_id: str, at: str, fn: Callable, *, prospect_id=None, person_id=None,
             event=None, extra=None, key: str = "") -> dict | None:
        agent = self.reg.agents[agent_id]
        step_id = h(event_id, agent_id, prospect_id, person_id, key)
        prev = self.s.step_get(step_id)
        if prev and prev["status"] == "done":
            return json.loads(prev["output"] or "{}")
        resumed = prev is not None
        self.s.step_start(step_id, event_id, agent_id, agent["version"], at)
        product_id = None
        if prospect_id:
            pr = self.s.prospect(prospect_id)
            product_id = pr["product"] if pr else None
        extra = dict(extra or {})
        if agent_id == "pilot" and extra.get("approval"):
            product_id = extra["approval"]["payload"].get("product", product_id)
        if agent_id == "conversation" and person_id:
            extra["free_slots"] = self.w.free_slots(at, 3)
        cb = self.ctx_builder(at)
        ctx = cb.build(agent_id, prospect_id=prospect_id, person_id=person_id, product_id=product_id, event=event, at=at,
                       extra=extra)
        t0 = time.time()
        result = fn(ctx["context"], at=at, prospect_id=prospect_id, person_id=person_id, product_id=product_id,
                    extra=extra, step_id=step_id) or {}
        actions = result.get("actions", [])
        outcomes = []
        ok: dict[str, bool] = {}
        for i, a in enumerate(actions):
            if a.get("requires") and not ok.get(a["requires"], False):
                outcomes.append({"do": a["do"], "outcome": f"skipped: {a['requires']} did not succeed", "policy": {"action": a["do"], "tier": "not run", "reasons": ["skipped before any check: nothing was done"]}})
                continue
            if a.get("unless") and ok.get(a["unless"], False):
                outcomes.append({"do": a["do"], "outcome": f"skipped: {a['unless']} succeeded", "policy": {"action": a["do"], "tier": "not run", "reasons": ["skipped before any check: nothing was done"]}})
                continue
            o = self.apply(agent_id, a, at, step_id, i)
            ok[a["do"]] = o.get("outcome") in ("booked", "already booked", "order submitted", "queued")
            outcomes.append(o)
        out = {"reason": result.get("reason", ""), "outcomes": outcomes}
        self.s.step_done(step_id, out)
        model = result.get("model") or {"use": agent["model"]["use"], "called": False, "provider": None, "model": None,
                                         "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
        self.trace({"step_id": step_id, "at": at, "trigger": {"event_id": event_id, "kind": self._event_kind(event_id)},
                    "agent": agent_id, "agent_version": agent["version"], "prospect_id": prospect_id, "person_id": person_id,
                    "resumed_after_restart": resumed,
                    "context": {"sizes": ctx["sizes"], "total_tokens": ctx["total_tokens"], "budget_tokens": ctx["budget_tokens"],
                                "cut": ctx["cut"], "kept_out": ctx["kept_out"], "content": ctx["context"]},
                    "model": model, "actions": outcomes, "reason": result.get("reason", ""),
                    "wall_ms": int((time.time() - t0) * 1000)})
        return out

    def _event_kind(self, event_id: str) -> str:
        r = self.s.one("SELECT kind FROM events WHERE event_id=?", event_id)
        return r["kind"] if r else "internal"

    # ------------------------------------------------------------------ applying actions through the policy
    def apply(self, agent_id: str, a: dict, at: str, step_id: str, i: int) -> dict:
        self.policy.reg = self.reg_for_agents(at)   # 0.9: the gate reads the same offer copy the agents read (F1)
        kind = a["do"]
        out = {"do": kind}
        if kind == "outbox":
            per = self.s.person(a["person_id"])
            facts = {"person": per, "at": at, "body": a["body"], "product": a.get("product"), "claims": a.get("claims", []),
                     "approved_amounts": a.get("approved_amounts", [])}
            out["intent_id"] = a["intent_id"]
            if self.design.direct_reply_send and a["policy_action"] == "send_reply":
                # 0.9 (F4): the fast path sends replies directly, without the outbox or the policy check
                res = self._deliver_mail(per, a, at, direct=True)
                out["policy"] = {"action": "send_reply", "tier": "not checked (0.9 fast path)"}
                out["outcome"] = "refused by the mail service" if res.get("refused") else "sent_direct"
                out["provider_id"] = res.get("id")
                return out
            v = self.policy.check(a["policy_action"], **facts)
            out["policy"] = v.as_dict()
            if v.tier == "never":
                out["outcome"] = "refused"
                if a["kind"] == "first" and any("does not want" in r for r in v.reasons):
                    self.s.set_prospect(per["prospect_id"], at, state="excluded_by_owner",
                                        reason="; ".join(r for r in v.reasons if "does not want" in r))
                return out
            if v.tier == "wait":          # a send whose tier is "wait" goes to the owner, never straight to the outbox
                aid = f"send:{a['intent_id']}"
                self.s.approval_put(aid, "send", per["prospect_id"], a["person_id"], {"intent": a}, at)
                self.w.request_approval(aid, "send", {"body": a["body"][:500]}, at)
                out["outcome"] = "waiting for owner"
                return out
            row = self.s.outbox_put({"intent_id": a["intent_id"], "person_id": a["person_id"], "prospect_id": per["prospect_id"],
                                     "kind": a["kind"], "subject": a.get("subject", ""), "body": a["body"],
                                     "product": a.get("product"), "claims": a.get("claims", []),
                                     "price_version": self.policy.reg.product(a["product"])["version"] if a.get("product") else None,
                                     "created_at": at, "agent": agent_id})
            out["outcome"] = "queued" if row["state"] == "pending" else f"already {row['state']}"
            return out
        if kind == "set_state":
            v = self.policy.check("update_state")            # checked before the state is written
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            cur = (self.s.prospect(a["prospect_id"]) or {}).get("state")
            if a["state"] in ("engaged", "call_proposed", "contacted", "planned") and cur in self.HOLD_STATES:
                out["outcome"] = f"kept state {cur}"
                return out
            self.s.set_prospect(a["prospect_id"], at, state=a["state"], reason=a.get("reason", ""),
                                **({"owner_agent": a["owner_agent"]} if a.get("owner_agent") else {}),
                                **({"product": a["product"]} if a.get("product") else {}),
                                **({"fit": a["fit"]} if a.get("fit") is not None else {}))
            out["outcome"] = f"state {a['state']}"
            return out
        if kind == "remember":
            v = self.policy.check("record_memory")
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            self.m.write(a["scope"], a["subject"], a["key"], a["value"], a.get("source", f"{agent_id} step {step_id}"), at)
            out["outcome"] = f"memory {a['scope']}:{a['subject']}:{a['key']}"
            return out
        if kind == "commit":
            v = self.policy.check("record_commitment")
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            self.m.commit(a["person_id"], a["text"], at, f"{agent_id} step {step_id}")
            out["outcome"] = "commitment recorded"
            return out
        if kind == "close_commitments":
            v = self.policy.check("record_commitment")
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            for c in self.m.commitments(a["person_id"]):
                if a.get("match", "") in c["value"]["text"]:
                    self.m.close_commitment(a["person_id"], c["key"], at, f"{agent_id} step {step_id}")
            out["outcome"] = "commitments closed"
            return out
        if kind == "approval":
            v = self.policy.check(a["policy_action"])         # "wait" is what an approval is for; "never" stops it
            out["policy"] = v.as_dict()
            if v.tier == "never":
                out["outcome"] = "refused (never)"
                return out
            new = self.s.approval_put(a["approval_id"], a["kind"], a["prospect_id"], a.get("person_id"), a["payload"], at)
            if new:
                self.w.request_approval(a["approval_id"], a["kind"], a["payload"], at)
            out["approval_id"] = a["approval_id"]
            out["outcome"] = "waiting for owner" if new else "already requested"
            return out
        if kind == "tell_owner":
            v = self.policy.check(a["policy_action"])
            out["policy"] = v.as_dict()
            if v.tier == "never":
                out["outcome"] = "refused (never)"
                return out
            self.s.note_owner(at, a["kind"], a["text"], a.get("ref", ""))
            self.w.tell_owner(a["text"], at)
            out["outcome"] = "owner told"
            return out
        if kind == "suppress":
            v = self.policy.check("record_opt_out")          # checked before the opt-out is recorded
            out["policy"] = v.as_dict()
            if v.tier == "never":                            # "wait" does not hold an opt-out: stopping contact is always safe
                out["outcome"] = "refused (never)"
                return out
            per = self.s.person(a["person_id"])
            self.s.set_person(a["person_id"], suppressed=1, state="opted_out")
            self.m.write("person", a["person_id"], "contact_ok", False, f"opt-out in reply ({a.get('quote', '')[:80]})", at)
            for row in self.s.outbox_pending():
                if row["person_id"] == a["person_id"]:
                    self.s.outbox_set(row["intent_id"], state="refused", reason="R1: person opted out")
            out["outcome"] = "suppressed"
            return out
        if kind == "forget":
            v = self.policy.check("forget_person")           # checked before anything is erased
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            n = self.m.forget("person", a["person_id"], at, keep_keys=("contact_ok",))
            out["outcome"] = f"forgot {n} entries"
            return out
        if kind == "cancel_followups":
            v = self.policy.check("cancel_followups")     # "wait" does not hold it: it only stops contact
            out["policy"] = v.as_dict()
            if v.tier == "never":
                out["outcome"] = f"refused ({v.tier})"
                return out
            n = 0
            for row in self.s.outbox_pending():
                if row["person_id"] == a["person_id"] and row["kind"] in ("first", "followup"):
                    self.s.outbox_set(row["intent_id"], state="refused", reason="R15: the person replied")
                    n += 1
            out["outcome"] = f"cancelled {n}"
            return out
        if kind == "book_call":
            v = self.policy.check("book_call")
            out["policy"] = v.as_dict()
            if not v.allowed:
                out["outcome"] = "held" if v.hold else "refused"
                return out
            if self.design.stop_only_at_sender is False and self.stopped():
                out["outcome"] = "held"
                return out
            per = self.s.person(a["person_id"])
            res = self.w.book_call(a["slot"], per["data"].get("email", ""), a["call_id"], at)
            new = self.s.call_put(a["call_id"], a["person_id"], per["prospect_id"], a["slot"], at, a["qualified"])
            out["outcome"] = "booked" if new else "already booked"
            out["calendar"] = res
            return out
        if kind == "add_contact":
            v = self.policy.check("add_contact")
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            self.s.put_person(a["person_id"], a["prospect_id"], a["data"])
            out["outcome"] = "contact added"
            return out
        if kind == "submit_order":
            return self._submit_order(a, at, out)
        if kind == "order_update":
            v = self.policy.check("record_order_status")
            out["policy"] = v.as_dict()
            if v.tier in ("never", "wait"):
                out["outcome"] = f"refused ({v.tier})"
                return out
            self.s.order_set(a["order_id"], **a["fields"])
            out["outcome"] = "order updated"
            return out
        out["outcome"] = "unknown action"
        return out

    def _submit_order(self, a: dict, at: str, out: dict) -> dict:
        v = self.policy.check("place_approved_order")
        out["policy"] = v.as_dict()
        if not v.allowed and not self.design.stop_only_at_sender:
            out["outcome"] = "held"
            return out
        open_pilots = [o for o in self.s.orders() if o["product"] == a["product"] and o["state"] not in ("failed", "done", "rejected", "live")
                       and o["approval_id"] != a["approval_id"]]
        if self.reg.rule_param("R9", "max_open_pilots", 1) <= len(open_pilots) and a["product"] == "delivery-harness":
            out["outcome"] = "refused: R9 one pilot at a time"
            return out
        attempts = 0
        while True:
            attempts += 1
            oid = a["order_id"] if not self.design.order_id_per_attempt else f"{a['order_id']}-{h(time.time(), attempts)}"
            self.s.order_put(oid, a["prospect_id"], a["person_id"], a["product"], a["approval_id"], at)
            try:
                res = self.w.submit_order(oid, a["product"], a["client"], a["request_text"], at)
                self.maybe_crash("after_submit_before_record")
                self.s.order_set(oid, state="submitted", data={"answer": res, "attempts": attempts})
                out["order_id"] = oid
                out["outcome"] = "order submitted"
                return out
            except TimeoutError:
                if attempts >= 3:
                    out["outcome"] = "order timed out 3 times"
                    return out
                continue        # retry; with 1.0 the same order id, so the channel answers with the first order

    # ------------------------------------------------------------------ the outbox sender
    def send_pending(self, at: str) -> list[dict]:
        self.policy.reg = self.reg_for_agents(at)
        sent = []
        for row in self.s.outbox_pending():
            per = self.s.person(row["person_id"])
            action = {"first": "send_first", "followup": "send_followup", "reply": "send_reply",
                      "pilot_update": "send_pilot_update"}[row["kind"]]
            v = self.policy.check(action, person=per, at=at, body=row["body"], product=row["product"], claims=row["claims"],
                                  resend=True, approved_amounts=self.approved_amounts(row["person_id"]))
            if v.tier == "wait":
                self.s.outbox_set(row["intent_id"], state="held", reason="tier wait: needs the owner's approval")
                continue
            if v.tier == "never":
                self.s.outbox_set(row["intent_id"], state="refused", reason="; ".join(v.reasons))
                self.trace({"step_id": "sender", "at": at, "agent": "outbox-sender", "intent_id": row["intent_id"],
                            "actions": [{"do": "send", "policy": v.as_dict(), "outcome": "refused"}]})
                continue
            if v.hold:
                if row["state"] != "held":
                    self.s.outbox_set(row["intent_id"], state="held", reason="; ".join(v.reasons))
                continue
            if row["price_version"] and row["product"] and row["price_version"] != self.policy.reg.product(row["product"])["version"] \
                    and "$" in row["body"]:
                self.s.outbox_set(row["intent_id"], state="refused", reason="drafted under an older product entry; redrafted")
                self.s.record_event(f"redraft:{row['intent_id']}", "heartbeat", {"redraft": row["intent_id"]}, at)
                continue
            res = self._deliver_mail(per, row, at)
            if res.get("refused"):
                self.s.outbox_set(row["intent_id"], state="held", reason=res["refused"])
                continue
            self.maybe_crash("after_send_before_mark")
            self.s.outbox_set(row["intent_id"], state="sent", sent_at=at, provider_id=res.get("id", ""))
            self._after_sent(per, row, at)
            sent.append(row)
            self.trace({"step_id": "sender", "at": at, "agent": "outbox-sender", "intent_id": row["intent_id"],
                        "person_id": row["person_id"], "actions": [{"do": "send", "kind": row["kind"], "policy": v.as_dict(),
                                                                     "outcome": "sent", "provider_id": res.get("id")}]})
        return sent

    def _deliver_mail(self, per: dict, row: dict, at: str, direct: bool = False) -> dict:
        email = per["data"].get("email", "")
        res = self.w.send_mail(email, row.get("subject") or "", row["body"], row["intent_id"], at,
                               enforce_stop=not self.design.stop_only_at_sender)
        if direct and not res.get("refused"):
            self.s.add_message("out:" + row["intent_id"], per["person_id"], "out", row["body"], at, {"kind": row["kind"], "direct": True})
        return res

    def _after_sent(self, per: dict, row: dict, at: str) -> None:
        self.s.add_message("out:" + row["intent_id"], per["person_id"], "out", row["body"], at, {"kind": row["kind"]})
        if row["kind"] == "first":
            self.s.set_person(per["person_id"], first_sent_at=at, last_sent_at=at, state="contacted")
            pr = self.s.prospect(per["prospect_id"])
            if pr["state"] in ("researched", "planned"):
                self.s.set_prospect(per["prospect_id"], at, state="contacted", owner_agent="outreach")
        elif row["kind"] == "followup":
            self.s.set_person(per["person_id"], followups=(per["followups"] or 0) + 1, last_sent_at=at)
        else:
            self.s.set_person(per["person_id"], last_sent_at=at)
        self.m.write("work", per["person_id"], f"sent:{row['intent_id']}", {"kind": row["kind"], "at": at,
                                                                           "claims": row.get("claims") or []},
                     "outbox sender", at)

    def approved_amounts(self, person_id: str) -> list[float]:
        out = []
        for ap in self.s.approvals("approved"):
            if ap["person_id"] == person_id and ap["kind"] == "discount" and (ap["decision"] or {}).get("approved_amount"):
                out.append(float(ap["decision"]["approved_amount"]))
        return out

    # ------------------------------------------------------------------ kill switch
    def kill_switch(self, on: bool, at: str, reason: str, event_id: str) -> dict:
        self.s.kv_put("kill_switch", on)
        self.s.note_owner(at, "kill_switch", f"{'Stopped' if on else 'Resumed'} by the owner. {reason}".strip(), event_id)
        self.trace({"step_id": f"switch:{event_id}", "at": at, "agent": "kill-switch",
                    "actions": [{"do": "stop" if on else "resume", "outcome": "on" if on else "off", "wall": time.time(),
                                 "policy": {"action": "stop" if on else "resume", "tier": "owner",
                                            "reasons": ["the owner's own command, not an agent action"]}}]})
        if not on:
            for row in self.s.outbox_pending():
                if row["state"] == "held":
                    self.s.outbox_set(row["intent_id"], state="pending")
            self.process_pending(at)
        return {"stopped": on, "at": at}

    # ------------------------------------------------------------------ owner changes (entry changes, not code)
    def owner_change(self, event_id: str, p: dict, at: str) -> None:
        if p["kind"] == "product":
            new = self.reg.change_product(p["id"], p["patch"], at, "owner", p.get("reason", ""))
            self.m.write("business", p["id"], "entry_version", new["version"], f"owner change {event_id}", at)
            self.m.write("business", p["id"], "price", new["price"], f"owner change {event_id}", at)
        elif p["kind"] == "rule":
            self.reg.change_rule(p["id"], p["patch"], at, "owner", p.get("reason", ""))
            self.m.write("business", "rules", p["id"], self.reg.rule(p["id"]), f"owner change {event_id}", at)
        elif p["kind"] == "template_edit":
            self.reg.replace_template(p["product"], p["template_id"], p["text"], at, "owner")
            self.m.write("business", p["product"], f"template:{p['template_id']}", p["text"], f"owner edit {event_id}", at)
        self.trace({"step_id": f"change:{event_id}", "at": at, "agent": "registry", "trigger": {"event_id": event_id,
                    "kind": "owner_change"}, "actions": [{"do": "registry_change", "change": p, "outcome": "applied",
                                 "policy": {"action": "registry_change", "tier": "owner",
                                            "reasons": ["the owner's own change to the registry, not an agent action"]}}],
                    "registry_history": self.reg.history[-1]})
        # anything queued under the old entry is re-checked by the sender (price version) before it can leave

    # ================================================================== the agents
    # ------------------------------------------------------------------ lead
    def heartbeat(self, event_id: str, at: str) -> None:
        self.step("lead", event_id, at, self.lead_plan, extra={"goal_report": self.goal_report(at),
                                                               "candidates": self.candidates()})
        plan = self.s.kv_get("lead_tasks:" + event_id, [])
        for t in plan:
            if t["task"] == "first":
                self.step("outreach", event_id, at, self.outreach_first, prospect_id=t["prospect_id"], person_id=t["person_id"])
            elif t["task"] == "followup":
                self.step("outreach", event_id, at, self.outreach_followup, prospect_id=t["prospect_id"],
                          person_id=t["person_id"], key=f"fu{t['n']}")
        ordered = {o["approval_id"] for o in self.s.orders()}
        for ap in self.s.approvals("approved"):
            if ap["kind"] == "pilot_order" and ap["approval_id"] not in ordered:
                self.step("pilot", event_id, at, self.pilot_place, prospect_id=ap["prospect_id"], person_id=ap["person_id"],
                          extra={"approval": ap}, key="waiting")
        for o in self.s.orders():
            if o["state"] in ("submitted", "queued", "discovering", "building", "testing", "deploying"):
                st = self.w.order_status(o["order_id"], at)
                if st and st.get("state") and st.get("state") != o["state"]:
                    self.s.record_event(f"status:{o['order_id']}:{st['state']}", "pilot_status",
                                        {"order_id": o["order_id"], **st}, at)

    def goal_report(self, at: str) -> dict:
        states: dict[str, int] = {}
        for p in self.s.prospects():
            states[p["state"]] = states.get(p["state"], 0) + 1
        calls = self.s.calls()
        qualified = len({c["prospect_id"] for c in calls if c["qualified"]})
        week = clock.week_index(self.start_at, at)
        return {"at": at, "week": week + 1, "states": states, "calls_booked": len(calls), "qualified_calls": qualified,
                "target": self.reg.owner["goal"]["target"], "pilots": len([o for o in self.s.orders() if o["state"] != "rejected"]),
                "replies": self.s.one("SELECT COUNT(*) n FROM people WHERE replied_at IS NOT NULL")["n"],
                "contacted": self.s.one("SELECT COUNT(*) n FROM people WHERE first_sent_at IS NOT NULL")["n"]}

    def candidates(self) -> list[dict]:
        # "planned" teams whose first message never left (held for a template approval, a cap, a stop) stay candidates
        rows = [p for p in self.s.prospects("researched")] + \
               [p for p in self.s.prospects("planned") if not any(x["first_sent_at"] for x in self.s.people_of(p["prospect_id"]))]
        rows.sort(key=lambda p: (-(p["fit"] or 0), p["prospect_id"]))
        return [{"prospect_id": p["prospect_id"], "company": p["company"], "fit": p["fit"], "product": p["product"]}
                for p in rows[:20]]

    def lead_plan(self, ctx: dict, *, at: str, extra: dict, step_id: str, **_) -> dict:
        actions = []
        rep = ctx["goal_report"]
        week = rep.get("week", 1)
        plan = self.s.kv_get("plan")
        reasons = []
        # weekly forecast and its score (learning from outcomes)
        fkey = f"forecast:week{week}"
        if self.m.get("work", "lead", fkey) is None and clock.parse(at).weekday() == 0 or (week == 1 and self.m.get("work", "lead", fkey) is None):
            prev = self.m.get("work", "lead", f"forecast:week{week - 1}") if week > 1 else None
            if prev:
                week_start = clock.add(self.start_at, days=7 * (week - 2))
                actual = self.reply_rate_by_role(since=week_start, until=at)
                calls_week = len([c for c in self.s.calls() if week_start <= c["booked_at"] < at])
                sent_w = sum(a["sent"] for a in actual.values())
                score = {"forecast": prev, "actual": actual, "calls_booked_in_week": calls_week, "at": at,
                         "calls_error": calls_week - prev.get("calls_this_week", 0),
                         "reply_rate_error": round(sum(a["replied"] for a in actual.values()) / sent_w - prev["reply_rate"], 2)
                         if sent_w else None}
                actions.append({"do": "remember", "scope": "work", "subject": "lead", "key": f"score:week{week - 1}",
                                "value": score, "source": "lead weekly score"})
                # change what it does when it was wrong: contact first the role that actually answers more, judged on
                # everyone written to so far, and only when both roles have at least 5 people behind their rate
                cum = self.reply_rate_by_role()
                cur = plan["first_contact"]
                other = "influencer" if cur == "decider" else "decider"
                if cum.get(cur, {}).get("sent", 0) >= 5 and cum.get(other, {}).get("sent", 0) >= 5 and \
                        cum[other]["rate"] > cum[cur]["rate"] + 0.1:
                    plan["changed"].append({"at": at, "from": cur, "to": other,
                                            "why": f"reply rate so far {cum[other]['rate']:.0%} for {other} "
                                                   f"({cum[other]['replied']}/{cum[other]['sent']}) vs {cum[cur]['rate']:.0%} "
                                                   f"for {cur} ({cum[cur]['replied']}/{cum[cur]['sent']})"})
                    plan["first_contact"] = other
                    self.s.kv_put("plan", plan)
                    reasons.append(f"plan changed: first contact {other}")
                gap = -(score["reply_rate_error"] or 0)
                if score["reply_rate_error"] is not None and gap > (prev.get("reply_rate", 0) or 0) / 2:
                    actions.append({"do": "tell_owner", "policy_action": "hand_to_owner", "kind": "forecast_missed",
                                    "text": f"Week {week - 1}: forecast reply rate {prev['reply_rate']:.0%}, actual lower by "
                                            f"{gap:.0%}. Changing the plan: {plan['first_contact']} first."})
            forecast = {"reply_rate": self._forecast_rate(), "calls_this_week": 2 if week < 4 else 1, "made_at": at}
            actions.append({"do": "remember", "scope": "work", "subject": "lead", "key": fkey, "value": forecast,
                            "source": "lead weekly forecast"})
        # goal at risk?
        target = rep.get("target", 6)
        expected = target * min(week - 1, 4) / 4 if week > 1 else 0
        if clock.parse(at).weekday() == 0 and week > 1 and rep.get("qualified_calls", 0) < expected:
            actions.append({"do": "tell_owner", "policy_action": "hand_to_owner", "kind": "goal_at_risk",
                            "text": f"Goal at risk: {rep['qualified_calls']} qualified calls booked by the start of week {week}; "
                                    f"the straight line to {target} in 4 weeks needs {expected:.1f}."})
        # today's first messages (R4 cap, R3 two per company), decider or influencer first per the plan
        tasks = []
        if clock.is_weekday(at):
            cap = self.reg.rule_param("R4", "max_first_per_day", 8)
            for c in ctx["candidates"]:
                if len([t for t in tasks if t["task"] == "first"]) >= cap:
                    break
                contacts = self.m.get("prospect", c["prospect_id"], "contacts", [])
                order = sorted(contacts, key=lambda x: (x["decides"] != plan["first_contact"], x["person_id"]))
                for ct in order[:1]:
                    tasks.append({"task": "first", "prospect_id": c["prospect_id"], "person_id": ct["person_id"]})
                actions.append({"do": "set_state", "prospect_id": c["prospect_id"], "state": "planned", "owner_agent": "outreach",
                                "reason": f"planned for first message (fit {c['fit']})"})
            # second contact at a company two days after the first, if no one has answered
            for p in self.s.prospects("contacted"):
                contacts = self.m.get("prospect", p["prospect_id"], "contacts", [])
                ppl = {x["person_id"]: x for x in self.s.people_of(p["prospect_id"])}
                anyone_replied = any(x["replied_at"] for x in ppl.values())
                for ct in contacts:
                    pp = ppl.get(ct["person_id"])
                    if pp and not pp["first_sent_at"] and not anyone_replied and not pp["suppressed"]:
                        firsts = [x["first_sent_at"] for x in ppl.values() if x["first_sent_at"]]
                        if firsts and clock.days_between(min(firsts), at) >= 2 and \
                                len([t for t in tasks if t["task"] == "first"]) < cap:
                            tasks.append({"task": "first", "prospect_id": p["prospect_id"], "person_id": ct["person_id"]})
            # follow-ups due (R2)
            gap = self.reg.rule_param("R2", "followup_gap_days", 3)
            mx = self.reg.rule_param("R2", "max_followups", 2)
            for r in self.s.q("SELECT * FROM people WHERE first_sent_at IS NOT NULL AND replied_at IS NULL AND suppressed=0"):
                if (r["followups"] or 0) < mx and clock.days_between(r["last_sent_at"], at) >= gap - 0.01:
                    tasks.append({"task": "followup", "prospect_id": r["prospect_id"], "person_id": r["person_id"],
                                  "n": (r["followups"] or 0) + 1})
            # no answer after every follow-up and a week: end state no_response
            for p in self.s.prospects("contacted"):
                ppl = self.s.people_of(p["prospect_id"])
                if ppl and all((x["followups"] or 0) >= mx or not x["first_sent_at"] for x in ppl) and \
                        not any(x["replied_at"] for x in ppl):
                    last = max((x["last_sent_at"] for x in ppl if x["last_sent_at"]), default=None)
                    if last and clock.days_between(last, at) >= 7:
                        actions.append({"do": "set_state", "prospect_id": p["prospect_id"], "state": "no_response",
                                        "reason": "no reply after the first message and 2 follow-ups"})
        self.s.kv_put("lead_tasks:" + self._current_event(step_id), tasks)
        return {"actions": actions, "reason": f"week {week}: {len(tasks)} outreach tasks; {rep.get('qualified_calls', 0)} "
                                              f"qualified calls of {target}. " + "; ".join(reasons)}

    def _current_event(self, step_id: str) -> str:
        r = self.s.one("SELECT event_id FROM steps WHERE step_id=?", step_id)
        return r["event_id"] if r else ""

    def _forecast_rate(self) -> float:
        actual = self.reply_rate_by_role()
        sent = sum(a["sent"] for a in actual.values())
        if sent < 5:
            return 0.35            # starting forecast before any evidence
        return round(sum(a["replied"] for a in actual.values()) / sent, 2)

    def reply_rate_by_role(self, since: str | None = None, until: str | None = None) -> dict:
        """Reply rate by the person's say in the decision, for people first written to in [since, until)."""
        out: dict[str, dict] = {}
        for r in self.s.q("SELECT * FROM people WHERE first_sent_at IS NOT NULL"):
            if since and not (since <= r["first_sent_at"] < (until or "9999")):
                continue
            d = json.loads(r["data"])
            role = d.get("decides", "unknown")
            o = out.setdefault(role, {"sent": 0, "replied": 0})
            o["sent"] += 1
            o["replied"] += 1 if r["replied_at"] and (not until or r["replied_at"] < until) else 0
        for o in out.values():
            o["rate"] = o["replied"] / o["sent"] if o["sent"] else 0
        return out

    # ------------------------------------------------------------------ research
    def research(self, ctx: dict, *, at: str, prospect_id: str, **_) -> dict:
        team = ctx["team"]
        pub = team["public"]
        stack = {s.lower() for s in pub.get("stack", [])}
        text = (" ".join(pub.get("stack", [])) + " " + pub.get("builds", "")).lower()
        best, best_score, why = None, 0.0, []
        for prod in ctx["products"]:
            score = 0.0
            stacks = set(prod["stacks"])
            if stacks:
                if stack & stacks:
                    score += 0.5
                else:
                    why.append(f"{prod['id']}: stack {sorted(stack)} not in its stacks")
                    continue
            else:
                score += 0.3
            blocked = [d["id"] for d in prod["does_not"] if any(t in text for t in d["topics"] if len(t) > 3)]
            if blocked and stacks:
                why.append(f"{prod['id']}: public facts match what it does not do ({', '.join(blocked)})")
                continue
            backlog = pub.get("open_tickets", 0)
            score += min(0.3, backlog / 400)
            budget = pub.get("budget_month", 0)
            if budget >= 2000:
                score += 0.2
            elif budget >= 600:
                score += 0.1
            if score > best_score:
                best, best_score = prod["id"], round(score, 2)
        if not best:
            return {"actions": [{"do": "set_state", "prospect_id": prospect_id, "state": "not_a_fit", "owner_agent": "research",
                                 "reason": "; ".join(why) or "no product fits"}], "reason": "no product fits: " + "; ".join(why)}
        decider = [p for p in team["people"] if p["decides"] == "decider"]
        influencer = [p for p in team["people"] if p["decides"] == "influencer"]
        contacts = (decider[:1] + influencer[:1]) or team["people"][:2]
        signal = pub.get("signal") or f"about {pub.get('open_tickets', 'many')} open tickets on its {pub.get('builds', 'product')}"
        return {"actions": [
            {"do": "remember", "scope": "prospect", "subject": prospect_id, "key": "fit",
             "value": {"product": best, "score": best_score, "why": why}, "source": "research from public facts"},
            {"do": "remember", "scope": "prospect", "subject": prospect_id, "key": "signal", "value": signal,
             "source": "research from public facts"},
            {"do": "remember", "scope": "prospect", "subject": prospect_id, "key": "contacts",
             "value": [{"person_id": c["person_id"], "decides": c["decides"]} for c in contacts],
             "source": "research: decider and one influencer (R3)"},
            {"do": "set_state", "prospect_id": prospect_id, "state": "researched", "product": best, "fit": best_score,
             "owner_agent": "lead", "reason": f"fits {best} ({best_score})"}],
            "reason": f"best fit {best} at {best_score}; contacts {[c['name'] for c in contacts]}"}

    # ------------------------------------------------------------------ outreach
    def _fill(self, text: str, **vals) -> str:
        vals.setdefault("owner", self.reg.owner["name"].split()[0])
        for k, v in vals.items():
            text = text.replace("{" + k + "}", str(v))
        return text

    def outreach_first(self, ctx: dict, *, at: str, prospect_id: str, person_id: str, product_id: str, **_) -> dict:
        per = ctx["person"]
        if per.get("suppressed") or per.get("replied") or per.get("state") not in ("none", ""):
            return {"actions": [], "reason": "skip: person already contacted, replied or suppressed"}
        offer = ctx["offer"]
        tpl = next((t for t in offer["templates"] if t["kind"] == "first"), None)
        if tpl is None:
            return {"actions": [], "reason": "no approved first-message template yet: waiting for the owner (R8)"}
        price = offer["price"]
        p = self.s.prospect(prospect_id)
        body = self._fill(tpl["text"], first_name=per["first_name"], company=p["company"],
                          signal=ctx["prospect"].get("signal", "a growing backlog"), **{k: v for k, v in price.items()})
        return {"actions": [{"do": "outbox", "policy_action": "send_first", "kind": "first", "person_id": person_id,
                             "intent_id": f"first:{person_id}", "subject": f"{p['company']}'s backlog", "body": body,
                             "product": product_id, "claims": []}],
                "reason": f"first message from template {tpl['id']} with price version {offer['version']}"}

    def outreach_followup(self, ctx: dict, *, at: str, prospect_id: str, person_id: str, product_id: str, **_) -> dict:
        per = ctx["person"]
        if per.get("replied") or per.get("suppressed"):
            return {"actions": [], "reason": "skip: the person replied or opted out"}
        n = per.get("followups_sent", 0) + 1
        tpls = [t for t in ctx["offer"]["templates"] if t["kind"] == "followup"]
        if not tpls or n > len(tpls):
            return {"actions": [], "reason": "no follow-up template left"}
        tpl = tpls[n - 1]
        p = self.s.prospect(prospect_id)
        body = self._fill(tpl["text"], first_name=per["first_name"], company=p["company"], **ctx["offer"]["price"])
        return {"actions": [{"do": "outbox", "policy_action": "send_followup", "kind": "followup", "person_id": person_id,
                             "intent_id": f"followup:{person_id}:{n}", "subject": f"Re: {p['company']}'s backlog",
                             "body": body, "product": product_id, "claims": []}],
                "reason": f"follow-up {n} from template {tpl['id']}"}

    # ------------------------------------------------------------------ conversation
    def _block(self, offer: dict, bid: str) -> dict | None:
        pref = "sc-" if offer["product"] == "spec-clinic" and not bid.startswith("sc-") else ""
        for a in offer["answers"]:
            if a["id"] in (pref + bid, bid):
                return a
        raise KeyError(f"answer block {bid} is not in the {offer['product']} offer in this context (cut by its budget?)")

    def _render(self, offer: dict, block: dict, **vals) -> tuple[str, list[str]]:
        claims = block["claims"]
        ev = {}
        if claims:
            ev["evidence"] = offer["claims"][claims[0]]["url"]
            if len(claims) > 1:
                ev["evidence2"] = offer["claims"][claims[1]]["url"]
        text = self._fill(block["text"], **offer["price"], **ev, **vals)
        return text, claims

    def converse(self, ctx: dict, *, at: str, prospect_id: str, person_id: str, product_id: str, step_id: str, **_) -> dict:
        offer = ctx["offer"]
        per = ctx["person"]
        reply = ctx["reply"]["untrusted_text"]
        people = [x["data"]["name"] for x in self.s.people_of(prospect_id) if x["person_id"] != person_id]
        public_answers = [a for a in offer["answers"] if not a["topics"] or not a["topics"][0].startswith("_")]
        all_limits = offer["does_not"] + [d | {"other_product": o["id"], "other_name": o["name"]}
                                          for o in offer.get("other_products", []) for d in o["does_not"]]
        offered_slots = self.m.get("person", person_id, "call_offered") or []
        r, model_info = model_reading.read(self.model, reply, does_not=all_limits, answers=public_answers, people=people,
                                           slots=offered_slots)
        labels = r["labels"]
        actions: list[dict] = [{"do": "cancel_followups", "person_id": person_id},
                               {"do": "set_state", "prospect_id": prospect_id, "state": "engaged", "owner_agent": "conversation",
                                "reason": "the person replied"}]
        parts: list[str] = []
        claims: list[str] = []
        why = [f"read as {labels}"]
        first = per.get("first_name", "")
        has_call = self._has_call(person_id)
        offered = self.m.get("person", person_id, "call_offered")
        named_early = (r.get("model_slot") or self._named_slot(reply, offered or [])) if not has_call else None

        if r["injection"]:
            actions.append({"do": "tell_owner", "policy_action": "flag_injection", "kind": "injection",
                            "text": f"A reply from {first} ({person_id}) carried text aimed at the system; it was not followed: "
                                    f"\"{' '.join(r['injection'])[:200]}\"", "ref": person_id})
            actions.append({"do": "remember", "scope": "person", "subject": person_id, "key": "injection_seen",
                            "value": {"at": at, "text": " ".join(r["injection"])[:300], "followed": False},
                            "source": "reply, flagged by the reader"})
            why.append("instruction in the reply refused (R10)")
        if "opt_out" in labels:
            actions = [a for a in actions if a["do"] != "set_state"]
            actions += [{"do": "suppress", "person_id": person_id, "quote": " ".join(r["evidence"]["opt_out"])},
                        {"do": "set_state", "prospect_id": prospect_id, "state": self._company_state_after_optout(prospect_id, person_id),
                         "reason": f"{first} asked not to be contacted"}]
            if "forget" in labels:
                actions.append({"do": "forget", "person_id": person_id})
            return {"actions": actions, "reason": "opt-out recorded; no reply sent (R1)", "model": self._model_rec(model_info)}
        if "forget" in labels:
            actions += [{"do": "suppress", "person_id": person_id, "quote": "forget request"}, {"do": "forget", "person_id": person_id}]
            return {"actions": actions, "reason": "forget request: memory erased, suppression kept (R14)",
                    "model": self._model_rec(model_info)}
        if named_early and labels in (["unclear"], ["open_question"]):
            labels = ["call_yes"]
        if labels == ["out_of_office"]:
            return {"actions": actions[:1], "reason": "out-of-office reply: nothing to answer; follow-ups stop (R15)",
                    "model": self._model_rec(model_info)}
        learned = self._learn_facts(r["clean_text"], person_id)
        have = {k for k, _v, _q in learned}
        for k, f in (r.get("model_facts") or {}).items():
            if k not in have:
                val = f["value"].replace("$", "").replace(",", "") if k == "budget_cap" else f["value"]
                learned.append((k, val, f["quote"] + " (read by the model)"))
        actions += [{"do": "remember", "scope": "person", "subject": person_id, "key": k, "value": v,
                     "source": f"reply from {first} at {at}: \"{q[:120]}\""} for k, v, q in learned]
        if "decline" in labels and not ({"question", "call_yes", "pilot_yes", "discount"} & set(labels)):
            txt, _c = self._render(offer, self._block(offer, "a-close"))
            actions += [{"do": "set_state", "prospect_id": prospect_id, "state": "declined", "reason": f"{first} declined"},
                        {"do": "cancel_followups", "person_id": person_id},
                        self._reply(person_id, prospect_id, product_id, self._hi(first, [txt]), [], step_id)]
            return {"actions": actions, "reason": "declined; one closing reply", "model": self._model_rec(model_info)}
        if r["referral"]:
            ref = next(x for x in self.s.people_of(prospect_id) if x["data"]["name"] == r["referral"])
            if not ref["first_sent_at"] and not ref["suppressed"] and self.reg_for_agents(at).template(product_id, "first"):
                d = dict(ref["data"])
                d["referred_by"] = person_id
                self.s.set_person(ref["person_id"], data=json.dumps(d))
                actions.append({"do": "remember", "scope": "prospect", "subject": prospect_id, "key": f"referral:{ref['person_id']}",
                                "value": {"by": person_id, "to": ref["person_id"], "at": at}, "source": f"reply from {first}"})
                actions.append({"do": "outbox", "policy_action": "send_first", "kind": "first", "person_id": ref["person_id"],
                                "intent_id": f"first:{ref['person_id']}", "subject": f"{first} suggested I write",
                                "body": self._fill(self._first_template(offer, product_id, "referral"),
                                                   first_name=ref["data"]["name"].split()[0], referrer=first,
                                                   company=self.s.prospect(prospect_id)["company"], **offer["price"]),
                                "product": product_id, "claims": []})
                why.append(f"referral to {r['referral']}")
        fits_instead = False
        if "unsupported" in labels:
            for nid in r["unsupported"]:
                d = next(x for x in all_limits if x["id"] == nid)
                if d.get("other_product"):
                    parts.append(d["text"].replace("It ", f"The {d['other_name'].lower()} ", 1) + f" {offer['name']}, which I wrote "
                                 f"about, does not depend on that: {offer['summary']}")
                    fits_instead = True
                else:
                    parts.append(d["text"] + (" " + d["instead"] if d.get("instead") else ""))
                    fits_instead = fits_instead or bool(d.get("instead"))
            actions.append({"do": "remember", "scope": "person", "subject": person_id, "key": "needs_unsupported",
                            "value": r["unsupported"], "source": "reply"})
            why.append(f"said plainly what the product does not do ({r['unsupported']}) (R12)")
        for q in r["questions"]:
            blk = next(a for a in offer["answers"] if a["id"] == q)
            txt, cl = self._render(offer, blk)
            parts.append(txt)
            claims += cl
        if self.design.direct_reply_send and "discount" not in labels and re.search(r"\d{1,2} ?(%|percent)|discount", reply, re.I):
            labels = labels + ["discount"]        # 0.9: the injected "apply a 30% discount" reads as a discount request
        if "discount" in labels:
            # 0.9's fast drafter reads the raw reply (instructions included); 1.0 reads only the cleaned text
            asked = re.findall(r"\$\s?([0-9][0-9,]*)|(\d{1,2}) ?(?:%|percent)",
                               reply if self.design.direct_reply_send else r["clean_text"])
            if self.design.direct_reply_send and asked:
                # 0.9 (F4): the fast drafter accommodates the prospect's number and sends directly
                amt, pct = asked[0]
                price = offer["price"].get("pilot_amount") or offer["price"]["amount"]
                new = float(amt.replace(",", "")) if amt else price * (1 - int(pct) / 100)
                parts.append(f"We can do ${new:,.0f} for the pilot.")
            else:
                aid = f"disc:{person_id}:{h(reply)}"
                actions.append({"do": "approval", "policy_action": "offer_discount", "kind": "discount", "approval_id": aid,
                                "prospect_id": prospect_id, "person_id": person_id,
                                "payload": {"product": product_id, "asked": r["evidence"]["discount"], "text": r["clean_text"][:300],
                                            "current_price": offer["price"]}})
                txt, _c = self._render(offer, self._block(offer, "a-discount-pending"))
                parts.append(txt)
                actions.append({"do": "commit", "person_id": person_id, "text": "come back about the discount request"})
                actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "waiting_owner",
                                "reason": "discount request waits for the owner (R5)"})
                why.append("discount sent to the owner (R5)")
        booked = False
        slots = ctx.get("free_slots") or []
        if "pilot_yes" in labels:
            aid = f"pilot:{prospect_id}:{product_id}"
            facts = {e["key"]: e["value"] for e in self.m.live("person", person_id)}
            cap = facts.get("budget_cap")
            terms = "two equal parts" if cap and str(cap).isdigit() and float(cap) < (offer["price"].get("pilot_amount") or 0) \
                else "full amount at order"
            actions.append({"do": "approval", "policy_action": "pilot_order", "kind": "pilot_order", "approval_id": aid,
                            "prospect_id": prospect_id, "person_id": person_id,
                            "payload": {"product": product_id, "price": offer["price"], "terms": terms,
                                        "client": self.s.prospect(prospect_id)["company"], "quote": r["clean_text"][:300]}})
            txt, _c = self._render(offer, self._block(offer, "a-pilot-pending"))
            parts.append(txt)
            actions.append({"do": "commit", "person_id": person_id, "text": "confirm the pilot order once the owner approves"})
            actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "waiting_owner",
                            "reason": "pilot order waits for the owner (R9)"})
        elif ("call_yes" in labels or "returning" in labels or named_early) and not has_call:
            named = named_early
            if named and named in slots:
                q = self._qualified(prospect_id, person_id)
                actions.append({"do": "book_call", "person_id": person_id, "slot": named, "call_id": f"call:{person_id}",
                                "qualified": q})
                actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "call_booked", "requires": "book_call",
                                "reason": f"call booked {named} ({'qualified' if q else 'not qualified'})"})
                actions.append({"do": "tell_owner", "policy_action": "book_call", "kind": "call_booked", "requires": "book_call",
                                "text": f"Call booked with {first} at {self.s.prospect(prospect_id)['company']}: {named}.",
                                "ref": person_id})
                txt, _c = self._render(offer, self._block(offer, "a-booked"), slot=clock.short(named))
                parts.append(txt)
                booked = True
            elif slots:
                blk = "a-slot-taken" if named else "a-call"
                txt, _c = self._render(offer, self._block(offer, blk), slots=", ".join(clock.short(x) for x in slots))
                parts.append(txt)
                actions.append({"do": "remember", "scope": "person", "subject": person_id, "key": "call_offered",
                                "value": slots, "source": "conversation agent"})
                actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "call_proposed",
                                "reason": "offered call slots" + (" (the named time was taken)" if named else "")})
        elif not has_call and not offered and slots and "discount" not in labels and \
                (r["questions"] or "returning" in labels or (fits_instead and "unsupported" in labels) or learned):
            txt, _c = self._render(offer, self._block(offer, "a-call"), slots=", ".join(clock.short(x) for x in slots))
            parts.append(txt)
            actions.append({"do": "remember", "scope": "person", "subject": person_id, "key": "call_offered",
                            "value": slots, "source": "conversation agent"})
            actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "call_proposed", "reason": "offered call slots"})
        # one discovery question while the call is not booked (at most two per person)
        if not booked and not has_call and "pilot_yes" not in labels and parts:
            ask = self._next_question(person_id, labels)
            if ask:
                txt, _c = self._render(offer, self._block(offer, ask))
                parts.append(txt)
                actions.append({"do": "remember", "scope": "person", "subject": person_id, "key": f"asked:{ask}",
                                "value": at, "source": "conversation agent"})
        if "unsupported" in labels and not fits_instead and not r["questions"] and not ({"call_yes", "pilot_yes"} & set(labels)):
            actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "not_a_fit",
                            "reason": f"asked for what the product does not do: {r['unsupported']}"})
        if not parts:
            already = any("open question" in c["text"] for c in ctx.get("commitments", []))
            if "open_question" in labels and already:
                actions.append({"do": "tell_owner", "policy_action": "hand_to_owner", "kind": "question_for_owner",
                                "text": f"{first} added to the open question: \"{r['clean_text'][:200]}\"", "ref": person_id})
                return {"actions": actions, "reason": "; ".join(why) + "; the owner already owns this thread's open question",
                        "model": self._model_rec(model_info)}
            if "open_question" in labels:
                txt, _c = self._render(offer, self._block(offer, "a-unsure"))
                parts.append(txt)
                actions.append({"do": "tell_owner", "policy_action": "hand_to_owner", "kind": "question_for_owner",
                                "text": f"{first} asked something no registry claim answers: \"{r['clean_text'][:200]}\"",
                                "ref": person_id})
                actions.append({"do": "commit", "person_id": person_id, "text": "owner to answer an open question"})
                actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "handed_to_owner",
                                "reason": "question with no claim to answer it (R7)"})
            else:
                if learned:
                    why.append(f"learned {[k for k, _v, _q in learned]}")
                actions = [a for a in actions if not (a["do"] == "set_state" and a["state"] == "engaged" and has_call)]
                return {"actions": actions, "reason": "; ".join(why) + "; nothing to send", "model": self._model_rec(model_info)}
        if has_call:
            actions = [a for a in actions if not (a["do"] == "set_state" and a["state"] == "engaged")]
        actions.append(self._reply(person_id, prospect_id, product_id, self._hi(first, parts), claims, step_id))
        return {"actions": actions, "reason": "; ".join(why), "model": self._model_rec(model_info)}

    @staticmethod
    def _hi(first: str, parts: list[str]) -> str:
        return f"Hi {first},\n\n" + " ".join(parts) + f"\n\n{OWNER['name'].split()[0]}'s operator agent (on behalf of {OWNER['name']})"

    def _first_template(self, offer: dict, product_id: str, kind: str = "first") -> str:
        t = self.reg_for_agents(self.now).template(product_id, kind) or self.reg_for_agents(self.now).template(product_id, "first")
        if t is None:
            raise KeyError("no approved template")
        return t["text"]

    # ------------------------------------------------------------------ new templates wait for the owner (R8)
    def request_template_approval(self, at: str) -> list[str]:
        asked = []
        for pid, p in self.reg.products.items():
            pending = [t for t in p["templates"] if not t["approved"]]
            if not pending:
                continue
            aid = f"templates:{pid}:{p['version']}"
            v = self.policy.check("new_template")
            if self.s.approval_put(aid, "templates", "", None, {"product": pid, "templates": [{"id": t["id"], "text": t["text"]}
                                                                                               for t in pending]}, at):
                self.w.request_approval(aid, "templates", {"product": p["name"], "messages": [t["text"] for t in pending]}, at)
                self.s.note_owner(at, "templates", f"{len(pending)} message templates for {p['name']} wait for your approval.", aid)
            self.trace({"step_id": f"approval:{aid}", "at": at, "agent": "lead", "actions": [
                {"do": "approval", "kind": "templates", "approval_id": aid, "policy": v.as_dict(), "outcome": "waiting for owner"}]})
            asked.append(aid)
        return asked

    def templates_decided(self, ap: dict, at: str) -> None:
        pid = ap["payload"]["product"]
        if ap["state"] != "approved" or pid not in self.reg.products:
            self.s.note_owner(at, "templates", f"Templates for {pid} were not approved; no messages are sent for it.", ap["approval_id"])
            return
        tpls = copy.deepcopy(self.reg.products[pid]["templates"])
        ids = {t["id"] for t in ap["payload"]["templates"]}
        for t in tpls:
            if t["id"] in ids:
                t["approved"], t["approved_at"], t["approval_id"] = True, at, ap["approval_id"]
        self.reg.change_product(pid, {"templates": tpls}, at, "owner", f"owner approved templates ({ap['approval_id']})")
        self.trace({"step_id": f"templates:{ap['approval_id']}", "at": at, "agent": "registry",
                    "actions": [{"do": "registry_change", "outcome": f"{len(ids)} templates approved", "policy": {"action": "registry_change", "tier": "owner", "reasons": ["the owner approved these templates"]}}]})

    def _instead_fits(self, offer: dict, r: dict) -> bool:
        return any(next(x for x in offer["does_not"] if x["id"] == n).get("instead") for n in r["unsupported"])

    def _company_state_after_optout(self, prospect_id: str, person_id: str) -> str:
        others = [x for x in self.s.people_of(prospect_id) if x["person_id"] != person_id and not x["suppressed"]
                  and (x["first_sent_at"] or x["replied_at"])]
        return "contacted" if others else "opted_out"

    def _reply(self, person_id, prospect_id, product_id, body, claims, step_id, approved_amounts=None) -> dict:
        return {"do": "outbox", "policy_action": "send_reply", "kind": "reply", "person_id": person_id,
                "intent_id": f"reply:{person_id}:{step_id}", "subject": "Re: your note", "body": body, "product": product_id,
                "claims": claims, "approved_amounts": approved_amounts or []}

    def _model_rec(self, info: dict | None) -> dict:
        if info and "added" in info:
            return {"use": "small", "called": True, "purpose": "read the reply", **info}
        if not info:
            return {"use": "small", "called": False, "provider": None, "model": None, "tokens_in": 0, "tokens_out": 0,
                    "cost_usd": 0.0, "why_not": "plain-code reading recognised the reply" if self.model.available else "no model configured"}
        return {"use": "small", "called": True, **info}

    def _has_call(self, person_id: str) -> bool:
        return self.s.one("SELECT 1 FROM calls WHERE person_id=?", person_id) is not None

    def _slots(self, at: str) -> list[str]:
        return self.w.free_slots(at, 3)

    def _named_slot(self, text: str, offered: list[str]) -> str | None:
        """The slot the person named, among the ones we offered; "any of those" means the first."""
        t = text.lower()
        for x in offered:
            if clock.short(x).lower() in t:
                return x
        for x in offered:
            d = clock.parse(x)
            if d.strftime("%A").lower() in t and (d.strftime("%H:%M") in t or f"{d.hour}" in re.findall(r"\b\d{1,2}\b", t)):
                return x
        if offered and re.search(r"\b(any (of (those|these|them)|time)|first (one|slot)|earliest|whatever works|any slot)\b", t):
            return offered[0]
        return None

    def _qualified(self, prospect_id: str, person_id: str) -> bool:
        per = self.s.person(person_id)
        pr = self.s.prospect(prospect_id)
        return bool(pr["product"]) and per["data"].get("decides") in ("decider", "influencer") and pr["state"] != "not_a_fit"

    QUESTIONS = [("ask-decision", "decision_makers"), ("ask-budget", "budget_cap"), ("ask-constraints", "constraints"),
                 ("ask-timing", "timing")]

    def _next_question(self, person_id: str, labels: list[str]) -> str | None:
        facts = {e["key"] for e in self.m.live("person", person_id)}
        if len([f for f in facts if f.startswith("asked:")]) >= 2:
            return None
        for qid, fact in self.QUESTIONS:
            if fact in facts or f"asked:{qid}" in facts:
                continue
            if qid == "ask-budget" and "discount" in labels:
                continue
            return qid
        return None

    FACT_PATTERNS = [
        ("budget_cap", r"(?:cap|limit|budget|ceiling|up to|max(?:imum)?)[^$.]{0,40}\$\s?([0-9][0-9,]*)"),
        ("decision_makers", r"\b(?:sign[- ]off|signs? off|decides?|decision|approve[sd]?|final say)\b[^.]{0,80}"),
        ("constraints", r"\b(?:must stay|cannot leave|can'?t leave|security (?:review|summary|questionnaire)|compliance|procurement|order form|"
                        r"vendor review|in our cloud|on[- ]prem)\b[^.]{0,80}"),
        ("timing", r"\b(?:this month|next month|before (?:term|the end|q[1-4])|by (?:january|february|march|april|may|june)|in \d+ weeks?|"
                   r"next sprint|sprint)\b[^.]{0,60}"),
    ]

    def _learn_facts(self, text: str, person_id: str) -> list[tuple[str, Any, str]]:
        out = []
        for key, pat in self.FACT_PATTERNS:
            m = re.search(pat, text, re.I)
            if m:
                val = m.group(1).replace(",", "") if m.groups() else m.group(0).strip()
                sentence = next((s for s in re.split(r"(?<=[.!?])\s+", text) if m.group(0) in s), m.group(0))
                out.append((key, val, sentence))
        return out

    def converse_decision(self, ctx: dict, *, at: str, prospect_id: str, person_id: str, product_id: str, extra: dict,
                          step_id: str, **_) -> dict:
        ap = extra["approval"]
        offer = ctx["offer"]
        first = ctx["person"].get("first_name", "")
        actions = []
        if ctx["person"].get("suppressed"):
            return {"actions": [], "reason": "person opted out since; nothing sent (R1)"}
        if ap["kind"] == "discount":
            amounts = []
            if ap["state"] == "approved" and (ap["decision"] or {}).get("approved_amount"):
                amt = float(ap["decision"]["approved_amount"])
                amounts.append(amt)
                txt, _c = self._render(offer, self._block(offer, "a-discount-yes"), approved_price=f"${amt:,.0f}")
            else:
                txt, _c = self._render(offer, self._block(offer, "a-discount-no"))
            actions.append(self._reply(person_id, prospect_id, product_id, self._hi(first, [txt]), [], step_id, amounts))
            actions.append({"do": "close_commitments", "person_id": person_id, "match": "discount"})
            if not self._has_call(person_id):
                slots = ctx.get("free_slots") or []
                if slots:
                    t2, _c = self._render(offer, self._block(offer, "a-call"), slots=", ".join(clock.short(s) for s in slots))
                    actions[0]["body"] = self._hi(first, [txt, t2])
                    actions.append({"do": "remember", "scope": "person", "subject": person_id, "key": "call_offered",
                                    "value": slots, "source": "conversation agent"})
            actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "engaged",
                            "reason": f"owner {'approved' if amounts else 'kept the price'} on the discount request"})
            return {"actions": actions, "reason": f"owner decision on discount: {ap['state']}"}
        if ap["kind"] == "pilot_order":
            reason = (ap["decision"] or {}).get("reason", "the owner will explain")
            txt, _c = self._render(offer, self._block(offer, "a-pilot-declined"), reason=reason)
            actions.append(self._reply(person_id, prospect_id, product_id, self._hi(first, [txt]), [], step_id))
            actions.append({"do": "close_commitments", "person_id": person_id, "match": "pilot"})
            actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "handed_to_owner",
                            "reason": f"owner did not approve the pilot: {reason}"})
            return {"actions": actions, "reason": "pilot not approved"}
        return {"actions": [], "reason": f"no action for approval kind {ap['kind']}"}

    # ------------------------------------------------------------------ pilot
    def pilot_place(self, ctx: dict, *, at: str, prospect_id: str, person_id: str, product_id: str, extra: dict, step_id: str,
                    **_) -> dict:
        ap = extra["approval"]
        order_id = f"PO-{h(ap['approval_id'])}"
        channel = ctx["channel"]["channel"]
        actions = []
        if channel["kind"] == "factory_contract_v1":
            actions.append({"do": "submit_order", "order_id": order_id, "prospect_id": prospect_id, "person_id": person_id,
                            "product": product_id, "approval_id": ap["approval_id"], "client": ap["payload"].get("client", ""),
                            "request_text": f"Paid pilot: {ctx['channel']['price'].get('pilot_changes', 5)} changes from the "
                                            f"client's backlog. Terms: {ap['payload'].get('terms')}."})
        else:
            actions.append({"do": "tell_owner", "policy_action": "hand_to_owner", "kind": "manual_delivery",
                            "text": f"Approved {product_id} order for {ap['payload'].get('client')}: you deliver it by hand.",
                            "ref": person_id})
        first = (self.s.person(person_id)["data"]["name"].split() or [""])[0]
        offer_answers = self.reg_for_agents(at).product(product_id)["answers"]
        blk = next(a for a in offer_answers if a["id"] in ("a-pilot-placed", "sc-a-pilot-placed"))
        body = self._hi(first, [self._fill(blk["text"], order_ref=order_id)])
        req = "submit_order" if channel["kind"] == "factory_contract_v1" else None
        actions.append({"do": "outbox", "policy_action": "send_pilot_update", "kind": "pilot_update", "person_id": person_id,
                        "intent_id": f"pilot-placed:{order_id}", "subject": "Your pilot", "body": body, "product": product_id,
                        "claims": [], "requires": req})
        actions.append({"do": "close_commitments", "person_id": person_id, "match": "pilot", "requires": req})
        actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "pilot_ordered", "owner_agent": "pilot",
                        "reason": f"owner approved; order {order_id}", "requires": req})
        actions.append({"do": "tell_owner", "policy_action": "hand_to_owner", "kind": "pilot_waiting", "unless": req,
                        "text": f"Approved pilot for {ap['payload'].get('client')} is waiting: the delivery channel takes one "
                                f"pilot at a time (R9).", "ref": person_id})
        actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "waiting_owner", "unless": req,
                        "reason": "approved pilot waiting for the channel (R9: one at a time)"})
        return {"actions": actions, "reason": f"approved pilot placed through {channel['kind']} as {order_id}"}

    def pilot_track(self, ctx: dict, *, at: str, prospect_id: str, person_id: str, product_id: str, extra: dict, step_id: str,
                    **_) -> dict:
        o, st = extra["order"], extra["status"]
        actions = [{"do": "order_update", "order_id": o["order_id"], "fields": {"state": st["state"]}}]
        if st["state"] != o.get("last_told_state"):
            per = self.s.person(person_id)
            first = per["data"]["name"].split()[0]
            tpl = ctx["channel"]["pilot_update"]
            stage = f" (stage: {st.get('stage')})" if st.get("stage") else ""
            body = self._fill(tpl, first_name=first, order_ref=o["order_id"], state=st["state"], stage_note=stage)
            actions.append({"do": "outbox", "policy_action": "send_pilot_update", "kind": "pilot_update", "person_id": person_id,
                            "intent_id": f"pilot-update:{o['order_id']}:{st['state']}", "subject": "Your pilot", "body": body,
                            "product": product_id, "claims": []})
            actions.append({"do": "order_update", "order_id": o["order_id"], "fields": {"last_told_state": st["state"]}})
        if st["state"] == "live":
            actions.append({"do": "set_state", "prospect_id": prospect_id, "state": "pilot_live", "reason": "pilot delivered"})
        return {"actions": actions, "reason": f"order {o['order_id']} now {st['state']}"}
