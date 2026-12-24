"""The owner's brief becomes the registry: in a market the system has not seen, the owner's offer, prices, evidence and
rules come from the owner's brief, not from my own product entries.

  extract(brief, model)   -> a structured offer: products (price, claims with the evidence the brief names, limits),
                             the owner's rules, the owner's people and the goal. The model reads the brief when one is
                             configured; plain code checks every claim's evidence quote is really in the brief and drops
                             the claim if not. Without a model, plain code extracts the prices and the owner's name and
                             makes no claims at all (the agents then hand questions to the owner).
  install(reg, offer, at) -> product entries (schema-checked) and rules added to the owner's entry. The new products'
                             message templates are NOT approved: rule R8 says a new template waits for the owner, so
                             the session asks the owner to approve them before any message goes out.
"""
from __future__ import annotations

import copy
import json
import re

from .registry import REG, Registry, validate

KINDS = ["contact", "frequency", "approval", "price", "truth", "safety", "delivery", "memory", "ownership", "calendar", "other"]
PARAMS_DOC = ("ban_contacts (list of names or emails never to write to), ban_companies (list of company names), "
              "max_first_per_day (number), max_followups (number), followup_gap_days (number), "
              "no_send_weekdays (list of 0-6, Monday=0), require_approval (list of: send_first, send_reply, book_call, "
              "quote_price, offer_payment_terms), max_discount_pct (number)")

PROMPT = """Read this business owner's brief for a sales assistant. Answer with one JSON object and nothing else:
{{"owner_name": "...", "business": "...",
  "products": [{{"name": "...", "summary": "<one sentence>", "delivers": "...", "unit": "<what one price buys>",
                "price": <number>, "pilot_price": <number or null>, "pilot_units": <number or null>,
                "payment_terms": ["..."], "fits": ["..."], "not_fit": ["..."],
                "claims": [{{"text": "<a capability claim the brief makes>", "evidence": "<the link or document name the brief gives for it>",
                             "quote": "<the exact sentence of the brief that states it>", "topics": ["3-6 short lowercase words"]}}],
                "does_not": [{{"text": "<something the product does not do>", "topics": ["..."]}}],
                "delivery": "<how orders are placed, e.g. submit_order>"}}],
  "rules": [{{"text": "<the rule as the brief states it>", "kind": "<one of {kinds}>", "params": {{}}}}],
  "owner_people": [{{"name": "...", "role": "..."}}],
  "goal": {{"text": "...", "target": <number or null>}}}}

Only include what the brief says. Never invent a price, a claim or evidence. For each rule, fill params only with
these keys, and only when the rule clearly means them: {params}.

BRIEF:
{brief}
"""


def brief_text(brief) -> str:
    if isinstance(brief, str):
        return brief
    lines = []

    def walk(x, prefix=""):
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, f"{prefix}{k}: " if not isinstance(v, (dict, list)) else f"{prefix}{k}.")
        elif isinstance(x, list):
            for v in x:
                walk(v, prefix)
        else:
            lines.append(f"{prefix}{x}")
    walk(brief)
    return "\n".join(lines)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def extract(brief, model=None) -> dict:
    text = brief_text(brief)
    out = {"source": "plain code", "model": None}
    data = None
    if model is not None and model.available:
        call = model.json_call(PROMPT.format(kinds=KINDS, params=PARAMS_DOC, brief=text[:14000]), max_tokens=1800)
        out["model"] = {k: call[k] for k in ("model", "provider", "tokens_in", "tokens_out", "cost_usd", "ms", "error")}
        data = call.get("data") if isinstance(call.get("data"), dict) else None
        if data:
            out["source"] = "model, checked by plain code"
    if not data:
        data = heuristic(text)
    # numbers may come back as text ("$900", "1,600 USD"): read them as numbers
    for p in data.get("products") or []:
        for k in ("price", "pilot_price", "pilot_units"):
            p[k] = _num(p.get(k))
    # a model reading with no priced product falls back to plain code's reading of the prices
    if not any(p.get("price") for p in data.get("products") or []):
        h = heuristic(text)
        if h.get("products"):
            data["products"] = h["products"]
            out["source"] += "; prices from plain code (the model gave none)"
        if not data.get("owner_name"):
            data["owner_name"] = h.get("owner_name")
    # guard: a claim stays only if its quote is in the brief
    nt = _norm(text)
    dropped = []
    for p in data.get("products") or []:
        keep = []
        for c in p.get("claims") or []:
            q = _norm(c.get("quote", ""))
            if q and q[:60] in nt and c.get("text"):
                keep.append(c)
            else:
                dropped.append(c.get("text", "")[:80])
        p["claims"] = keep
    out.update(data)
    out["dropped_claims"] = dropped
    out["brief_chars"] = len(text)
    return out


def _num(v):
    if v is None or isinstance(v, (int, float)):
        return v
    m = re.search(r"[0-9][0-9,]*(?:\.[0-9]+)?", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def heuristic(text: str) -> dict:
    """Without a model: the owner's name and the prices plain code can find; no claims."""
    owner = None
    m = re.search(r"(?i:owner|founder|you work for)\W+([A-Z][a-z]+ [A-Z][a-z]+)", text)
    if m:
        owner = m.group(1)
    amounts = [float(a.replace(",", "")) for a in re.findall(r"\$\s?([0-9][0-9,]*(?:\.[0-9]+)?)", text)]
    price = amounts[0] if amounts else None
    name = None
    m = re.search(r"(?i:product|offer|service)\W+([A-Z][\w ]{2,40}?)(?:,|\.|$)", text)
    if m:
        name = m.group(1).strip()
    return {"owner_name": owner, "products": [{"name": name or "The offer", "summary": (text.strip().split("\n")[0])[:190],
                                               "delivers": "", "unit": "per order", "price": price, "pilot_price": None,
                                               "pilot_units": None, "payment_terms": [], "fits": [], "not_fit": [],
                                               "claims": [], "does_not": [], "delivery": ""}] if price else [],
            "rules": [], "owner_people": [], "goal": {}}


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "offer").lower()).strip("-")[:30] or "offer"


def to_product(p: dict, base: dict) -> dict:
    """Build a product entry in my schema from one extracted product, reusing the base entry's generic blocks."""
    pid = _slug(p.get("name"))
    pilot = p.get("pilot_price") and p.get("pilot_units")
    claims, answers = [], []
    for i, c in enumerate(p.get("claims") or [], 1):
        cid = f"{pid}:C{i}"
        ev = str(c.get("evidence") or "the owner's brief")
        claims.append({"id": cid, "text": c["text"], "topics": [t.lower() for t in (c.get("topics") or [])][:6],
                       "evidence": {"file": ev, "url": ev if ev.startswith("https://") else "", "shows": c.get("quote", "")[:200]}})
        answers.append({"id": f"a-c{i}", "topics": [t.lower() for t in (c.get("topics") or [])][:6] or [w for w in
                        re.findall(r"[a-z]{5,}", c["text"].lower())][:4],
                        "text": c["text"].rstrip(".") + " ({evidence}).", "claims": [cid]})
    answers.append({"id": "a-price", "topics": ["price", "cost", "how much", "pricing", "quote", "budget"],
                    "text": ("The price is {unit_price}; a {pilot_changes}-unit pilot is {pilot_price}." if pilot
                             else "The price is {unit_price}."), "claims": []})
    if p.get("payment_terms"):
        answers.append({"id": "a-terms", "topics": ["payment terms", "installments", "split", "pay later", "invoice"],
                        "text": "Payment terms: " + "; ".join(p["payment_terms"]) + ".", "claims": []})
    # generic internal blocks (call, booked, discount pending, ...) from the base entry, with its own ids
    for a in base["answers"]:
        if a["topics"] and a["topics"][0] == "_internal":
            b = copy.deepcopy(a)
            b["id"] = b["id"].replace("sc-", "", 1)
            if not pilot:
                b["text"] = b["text"].replace("{pilot_price} for a {pilot_changes}-change pilot", "{unit_price}") \
                    .replace(", and it can be paid in two equal parts", "").replace(
                    " It can be paid in two equal parts: half at order, half on acceptance.", "")
            answers.append(b)
    price_line = "a {pilot_changes}-unit pilot is {pilot_price}" if pilot else "the price is {unit_price}"
    summary = (p.get("summary") or p.get("name") or "")[:190]
    templates = [
        {"id": f"{pid}-first", "kind": "first", "approved": False,
         "text": "Hi {first_name}, I saw that {company} has {signal}. " + summary.rstrip(".") + "; " + price_line +
                 ". Would a 20-minute call with {owner} to see if it fits be useful?"},
        {"id": f"{pid}-referral", "kind": "referral", "approved": False,
         "text": "Hi {first_name}, {referrer} suggested I write to you about {company}. " + summary.rstrip(".") + "; "
                 + price_line + ". Would a 20-minute call with {owner} be useful?"},
        {"id": f"{pid}-followup-1", "kind": "followup", "approved": False,
         "text": "Hi {first_name}, following up on my note about " + (p.get("name") or "our offer") +
                 " for {company}. Happy to answer any question before you decide on a call."},
        {"id": f"{pid}-followup-2", "kind": "followup", "approved": False,
         "text": "Hi {first_name}, one last note from me. If this is not a priority now, no problem, and I will not "
                 "write again unless you reply."},
        {"id": f"{pid}-pilot-update", "kind": "pilot_update", "approved": False,
         "text": "Hi {first_name}, an update on your order {order_ref}: it is {state}{stage_note}. I will write again when it moves."},
    ]
    price = {"currency": "USD", "amount": float(p.get("price") or 0), "unit": p.get("unit") or "per order",
             "payment_terms": p.get("payment_terms") or [], "approved_by": "the owner's brief", "approved_at": "session start"}
    if pilot:
        price["pilot"] = {"changes": int(p["pilot_units"]), "amount": float(p["pilot_price"])}
    rec = {"id": pid, "version": "1.0.0", "name": p.get("name") or "The offer", "summary": summary or "The owner's offer",
           "delivers": p.get("delivers") or summary or "See the owner's brief.",
           "for_whom": {"fits": p.get("fits") or [], "does_not_fit": p.get("not_fit") or [], "stacks": []},
           "price": price, "claims": claims or [], "templates": templates, "answers": answers,
           "does_not": [{"id": f"{pid}:N{i}", "text": d["text"], "topics": [t.lower() for t in d.get("topics") or []][:8] or
                         [w for w in re.findall(r"[a-z]{5,}", d["text"].lower())][:4]}
                        for i, d in enumerate(p.get("does_not") or [], 1) if d.get("text")],
           "delivery_channel": {"kind": "factory_contract_v1" if "order" in (p.get("delivery") or "submit_order") else "owner_by_hand",
                                "tools": ["submit_order", "order_status"], "one_at_a_time": False,
                                "idempotency": "the order id is derived from the owner's approval"}}
    if not rec["claims"]:
        # schema needs at least one claim: the only claim with no evidence needed is the price itself, stated by the owner
        rec["claims"] = [{"id": f"{pid}:C0", "text": f"The price is set by the owner: {price['amount']:,.0f} {price['unit']}.",
                          "topics": ["price"], "evidence": {"file": "the owner's brief", "url": "", "shows": "price"}}]
    validate("product", rec)
    return rec


def rule_records(rules: list[dict], source: str, start: int = 100) -> list[dict]:
    out = []
    for i, r in enumerate(rules or []):
        if not r.get("text"):
            continue
        params = {k: v for k, v in (r.get("params") or {}).items() if k in PARAMS_DOC}
        out.append({"id": f"R{start + i}", "text": str(r["text"])[:500], "owner": source, "scope": {"level": "business"},
                    "kind": r.get("kind") if r.get("kind") in KINDS else "other", "params": params, "source": source})
    return out


def install(reg: Registry, offer: dict, at: str) -> dict:
    """Replace the products with the brief's, add the brief's rules, set the owner's name and goal. Returns what changed."""
    base = reg.products.get("delivery-harness") or next(iter(reg.products.values()))
    new = {}
    for p in offer.get("products") or []:
        if p.get("price") in (None, ""):
            continue
        rec = to_product(p, base)
        new[rec["id"]] = rec
    owner = copy.deepcopy(reg.owner)
    if offer.get("owner_name"):
        owner["name"] = offer["owner_name"]
    goal = offer.get("goal") or {}
    if goal.get("text"):
        owner["goal"]["text"] = goal["text"][:300]
    if isinstance(goal.get("target"), (int, float)) and goal["target"] > 0:
        owner["goal"]["target"] = int(goal["target"])
    existing = {r["id"] for r in owner["rules"]}
    added = [r for r in rule_records(offer.get("rules"), "the owner's brief") if r["id"] not in existing]
    owner["rules"] += added
    owner["people"] = offer.get("owner_people") or []
    major, minor, _ = (int(x) for x in owner["version"].split("."))
    owner["version"] = f"{major}.{minor + 1}.0"
    validate("owner", owner)
    reg.owner = owner
    if new:
        reg.products = new
    else:
        # nothing priced in the brief: keep nothing of mine on sale by mistake; the owner is told and outreach waits
        for p in reg.products.values():
            for t in p["templates"]:
                t["approved"] = False
    reg.history.append({"kind": "brief", "id": "session", "from": "registry on disk", "to": list(new) or "unchanged",
                        "at": at, "by": "owner's brief", "reason": f"{len(new)} products, {len(added)} rules from the brief",
                        "patch": {}})
    return {"products": list(new), "no_priced_product": not new, "source": offer.get("source"),
            "rules_added": [r["id"] for r in added], "owner": owner["name"],
            "claims": {pid: len(p["claims"]) for pid, p in new.items()}, "dropped_claims": offer.get("dropped_claims", [])}


RULES_PROMPT = """These are things the business owner or the owner's people said. List each rule they state for a sales
assistant. Answer with one JSON object and nothing else: {{"rules": [{{"text": "<the rule in their words>",
"kind": "<one of {kinds}>", "params": {{}}}}]}}. Fill params only with these keys, and only when the rule clearly means
them: {params}. If they state no rule, answer {{"rules": []}}.

WHAT THEY SAID:
{text}
"""

WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}


def rules_from_text(text: str, model=None) -> tuple[list[dict], dict | None]:
    """Turn what the owner or the owner's people said into rules with enforceable params where possible."""
    if model is not None and model.available:
        call = model.json_call(RULES_PROMPT.format(kinds=KINDS, params=PARAMS_DOC, text=text[:6000]), max_tokens=700)
        data = call.get("data") if isinstance(call.get("data"), dict) else None
        rec = {k: call[k] for k in ("model", "provider", "tokens_in", "tokens_out", "cost_usd", "ms", "error")}
        if data and isinstance(data.get("rules"), list):
            return data["rules"], rec
    rules = []
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        s = sent.strip()
        low = s.lower()
        if not s:
            continue
        m = re.search(r"(?:never|do not|don'?t|no one should)\s+(?:contact|email|write to|message)\s+(?:anyone at\s+)?([A-Z][\w&.\- ]{1,40})", s)
        if m:
            rules.append({"text": s, "kind": "contact", "params": {"ban_companies": [m.group(1).strip(" .")]}})
            continue
        m = re.search(r"no more than (\d+) (?:first |new |cold )?(?:messages|emails)(?: a| per) day", low)
        if m:
            rules.append({"text": s, "kind": "frequency", "params": {"max_first_per_day": int(m.group(1))}})
            continue
        m = re.search(r"(?:at most|no more than|max(?:imum)?) (\d+) follow[- ]?ups?", low)
        if m:
            rules.append({"text": s, "kind": "frequency", "params": {"max_followups": int(m.group(1))}})
            continue
        days = [d for w, d in WEEKDAYS.items() if w in low]
        if days and re.search(r"\b(no|never|don'?t|not)\b.*\b(email|message|send|contact|write)", low):
            rules.append({"text": s, "kind": "calendar", "params": {"no_send_weekdays": days}})
            continue
        if re.search(r"\b(rule|never|always|must|only|don'?t|do not|approval|approve)\b", low):
            rules.append({"text": s, "kind": "other", "params": {}})
    return rules, None
