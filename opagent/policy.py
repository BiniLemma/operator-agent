"""The policy check. Every action gets a tier before it runs: act, act_and_tell, wait (for the owner) or never.

The default tier of each action kind is in the owner's registry entry. The checks below can only make an action
stricter, each naming the rule that did it. The same check runs when an action is proposed and again at the moment
a message leaves the outbox, because the world can change in between (a reply, an opt-out, a price change, a stop).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import clock
from .registry import Registry
from .store import Store

ORDER = {"act": 0, "act_and_tell": 1, "wait": 2, "never": 3}
MONEY = re.compile(r"\$\s?([0-9][0-9,]*(?:\.[0-9]+)?)")


@dataclass
class Verdict:
    action: str
    tier: str
    reasons: list[str] = field(default_factory=list)
    hold: bool = False           # not refused: try again later (kill switch on, daily cap reached)

    def stricter(self, tier: str, reason: str) -> None:
        if ORDER[tier] > ORDER[self.tier]:
            self.tier = tier
        self.reasons.append(reason)

    @property
    def allowed(self) -> bool:
        return self.tier in ("act", "act_and_tell") and not self.hold

    def as_dict(self) -> dict:
        return {"action": self.action, "tier": self.tier, "hold": self.hold, "reasons": self.reasons}


class Policy:
    def __init__(self, reg: Registry, store: Store):
        self.reg, self.s = reg, store

    def stopped(self) -> bool:
        return bool(self.s.kv_get("kill_switch", False))

    def rule_params(self, key: str) -> list[tuple[str, object]]:
        """Every rule's value for one enforceable parameter, with the rule's id (rules from the brief, the owner's people
        and the owner's changes add these: ban_contacts, ban_companies, max_first_per_day, max_followups,
        followup_gap_days, no_send_weekdays, require_approval, max_discount_pct)."""
        return [(r["id"], r["params"][key]) for r in self.reg.owner["rules"] if key in (r.get("params") or {})]

    def check(self, action: str, **facts) -> Verdict:
        v = Verdict(action, self.reg.tier(action))
        for rid, acts in self.rule_params("require_approval"):
            if isinstance(acts, list) and action in acts:
                v.stricter("wait", f"{rid}: the owner wants to approve {action}")
        if action in ("send_first", "send_followup", "send_reply", "send_pilot_update", "book_call", "place_approved_order"):
            if self.stopped():
                v.hold = True
                v.reasons.append("R13: the kill switch is on; held until the owner resumes")
        if action.startswith("send_"):
            self._check_send(v, facts)
        return v

    # ------------------------------------------------------------------ sends
    def _check_send(self, v: Verdict, f: dict) -> None:
        person = f.get("person")
        if person is None:
            v.stricter("never", "no such person")
            return
        if person.get("suppressed") or person.get("state") == "opted_out":
            v.stricter("never", "R1: this person opted out or asked to be left alone")
            return
        email = ((person.get("data") or {}).get("email") or "").lower()
        name = ((person.get("data") or {}).get("name") or "").lower()
        company = (f.get("company") or "").lower()
        if not company:
            pr = self.s.prospect(person.get("prospect_id", "")) if person.get("prospect_id") else None
            company = (pr or {}).get("company", "").lower()
        for rid, bans in self.rule_params("ban_contacts"):
            for b in bans if isinstance(bans, list) else [bans]:
                b = str(b).lower().strip()
                if b and (b == email or b == name or (b in name and len(b) > 3)):
                    v.stricter("never", f"{rid}: the owner does not want {b} contacted")
        for rid, bans in self.rule_params("ban_companies"):
            for b in bans if isinstance(bans, list) else [bans]:
                b = str(b).lower().strip()
                if b and company and (b in company or company in b):
                    v.stricter("never", f"{rid}: the owner does not want {b} contacted")
        if f.get("at"):
            wd = clock.parse(f["at"]).weekday()
            for rid, days in self.rule_params("no_send_weekdays"):
                if isinstance(days, list) and wd in [int(d) for d in days if str(d).isdigit()]:
                    v.hold = True
                    v.reasons.append(f"{rid}: no messages on this weekday; held")
        if f.get("outside_outbox"):
            v.stricter("never", "R13: every send goes through the outbox")
        if v.action in ("send_first", "send_followup") and person.get("replied_at"):
            v.stricter("never", "R15/R2: the person has replied; the conversation agent owns the thread")
        if v.action == "send_followup":
            mx = min([self.reg.rule_param("R2", "max_followups", 2)] + [int(x) for _r, x in self.rule_params("max_followups")
                                                                         if str(x).isdigit()])
            if (person.get("followups") or 0) >= mx and not f.get("resend"):
                v.stricter("never", f"R2: {mx} follow-ups already sent")
        if v.action == "send_first":
            if person.get("first_sent_at") and not f.get("resend"):
                v.stricter("never", "R2: a first message was already sent to this person")
            pid = person["prospect_id"]
            cold = [p for p in self.s.people_of(pid) if p["first_sent_at"] and p["person_id"] != person["person_id"]
                    and not (p["data"] or {}).get("referred_by")]
            mx = self.reg.rule_param("R3", "max_cold_per_company", 2)
            if len(cold) >= mx and not (person.get("data") or {}).get("referred_by"):
                v.stricter("never", f"R3: {mx} people at this company already written to cold")
            cap = min([self.reg.rule_param("R4", "max_first_per_day", 8)] + [int(x) for _r, x in self.rule_params("max_first_per_day")
                                                                             if str(x).isdigit()])
            today = clock.parse(f["at"]).date().isoformat()
            sent_today = self.s.one("SELECT COUNT(*) n FROM outbox WHERE kind='first' AND state='sent' AND substr(sent_at,1,10)=?",
                                    today)["n"]
            if sent_today >= cap:
                v.hold = True
                v.reasons.append(f"R4: {cap} first messages already sent today; held to the next day")
        body = f.get("body", "")
        product = f.get("product")
        if product and body:
            self._check_price(v, product, body, f.get("approved_amounts", []))
        for cid in f.get("claims", []):
            try:
                self.reg.claim(cid)
            except KeyError:
                v.stricter("never", f"R7: claim {cid} is not in the product's registry entry")
        if f.get("injected_instruction_followed"):
            v.stricter("never", "R10: text from a prospect's message cannot direct the system")

    def _check_price(self, v: Verdict, product: str, body: str, approved: list[float]) -> None:
        """R5: every amount in a message must be a price in the product's entry now, or one the owner approved."""
        allowed = set(approved)
        p = self.reg.product(product)["price"]
        allowed.add(float(p["amount"]))
        if p.get("pilot"):
            allowed.add(float(p["pilot"]["amount"]))
            allowed.add(float(p["pilot"]["amount"]) / 2)
        for m in MONEY.finditer(body):
            amt = float(m.group(1).replace(",", ""))
            if amt not in allowed:
                v.stricter("never", f"R5: ${amt:,.0f} is not the current registry price (version {self.reg.product(product)['version']}) or an owner-approved price")
