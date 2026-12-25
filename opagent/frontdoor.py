"""The operator front door: the five tools Sim Hours calls (contract operator@1.0.0, "General operator front door").

  describe       who this agent is (the health check)
  start_session  Sim Hours opens a session with a brief, the goal and the world's MCP door tokens
  deliver        one event in virtual time; the same event id twice returns the first answer
  status         health and progress
  stop           the kill switch: nothing is sent, booked or ordered until the owner resumes

Each event is written to the store before deliver answers (fix F2), then worked by the engine in a background
thread, so deliver answers within its deadline even when the world is slow.

The exact input fields of these tools are not published outside Sim Hours' contract check. The handlers accept any
fields, look for the ones they need under the usual names, and record every input's keys (never secrets) in
data/sessions/<session>/inputs.jsonl, so the first contract check and the practice market show what Sim Hours sends.
"""
from __future__ import annotations

import json
import os
import pathlib
import queue
import re
import threading
import time
import traceback

from . import clock
from .design import CURRENT
from .engine import Engine, h
from .llm import Model
from .mcp_client import MCPClient
from .registry import Registry
from .store import Store

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = pathlib.Path(os.environ.get("OPERATOR_DATA", ROOT / "data"))
VERSION = "1.0.0"
SECRET_KEYS = re.compile(r"token|secret|key|authorization|password|bearer", re.I)


def redact(obj):
    if isinstance(obj, dict):
        return {k: ("<redacted>" if SECRET_KEYS.search(k) else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    if isinstance(obj, str) and re.search(r"(swrelay|swanpat|Bearer)\S*", obj):
        return "<redacted>"
    return obj


def find(d, *names, default=None):
    """Find the first of several key names anywhere in a nested dict (breadth first)."""
    if not isinstance(d, dict):
        return default
    todo = [d]
    while todo:
        cur = todo.pop(0)
        for n in names:
            if n in cur and cur[n] not in (None, ""):
                return cur[n]
        todo += [v for v in cur.values() if isinstance(v, dict)]
    return default


TEST_WORLDS: dict = {}          # tests register a stand-in world under a "test://" url; never used with Sim Hours


# ====================================================================== the Sim Hours world, through its MCP tools
class SimHoursWorld:
    """The services the agents work through in the market week, reached with the session's door tokens.

    Tools are found by name when the session starts (Sim Hours' contract page lists them); each service below looks
    for a tool whose name matches its pattern and records which one it used. Anything not found is reported in
    status() and in data/sessions/<id>/world_tools.json, never guessed silently."""

    PATTERNS = {
        "send_mail": r"(mail|email|message)s?_(send|compose|reply)|send_(mail|email|message)",
        "list_mail": r"(mail|email|inbox|message)s?_(list|inbox|read|search|get)",
        "free_slots": r"calendar_(free|slots|availability|list)|(free|available)_slots",
        "book_call": r"calendar_(book|create|schedule|event)|book_(call|meeting)",
        "request_approval": r"approval(s)?_(request|create|submit|ask)|request_approval",
        "approval_status": r"approval(s)?_(get|status|list|decision)",
        "submit_order": r"submit_order|order(s)?_(submit|create|place)",
        "order_status": r"order_status|order(s)?_(get|status)",
        "pipeline_update": r"pipeline_(update|set|record|write|upsert)|record_(update|set)",
        "pipeline_list": r"pipeline_(list|get|read|search)",
        "directory": r"(market|directory|people|contacts?|prospects?|companies|accounts?)_(list|search|get|read)",
        "owner_brief": r"(brief|owner|offer|price|rules?)_(get|read|list)",
        "notify_owner": r"(owner|chat|team)_(notify|message|post|send)|notify_owner",
        "ask_person": r"ask_(person|people|owner|team)|(person|people|team|owner)_ask|^ask$|ask_question",
    }

    def __init__(self, session: dict, store: Store, log_dir: pathlib.Path):
        self.s = store
        self.log_dir = log_dir
        mcp = find(session, "mcp") or {}
        url = mcp.get("url") or find(session, "mcp_url", "world_url", "url")
        headers = mcp.get("headers") or {}
        world = session.get("world") if isinstance(session.get("world"), dict) else {}
        tok = find(session, "token", "door_token", "world_token", "operator_token", "agent_token", "bearer") or \
            next((v for k, v in world.items() if k.endswith("token") and isinstance(v, str)), None)
        if tok and not headers:
            headers = {"Authorization": f"Bearer {tok}"}
        self.client = MCPClient(url, headers) if url and str(url).startswith("http") else TEST_WORLDS.get(str(url))
        self.tools: dict[str, dict] = {}
        self.map: dict[str, str] = {}
        self.calls: list[dict] = []

    def connect(self) -> dict:
        if not self.client:
            return {"connected": False, "reason": "no world MCP url in the session"}
        tools = self.client.list_tools()
        self.tools = {t["name"]: t for t in tools}
        for svc, pat in self.PATTERNS.items():
            for name in sorted(self.tools):
                if re.search(pat, name, re.I):
                    self.map[svc] = name
                    break
        (self.log_dir / "world_tools.json").write_text(json.dumps(
            {"tools": [{"name": t["name"], "description": t.get("description", ""), "input_schema": t.get("inputSchema", {})}
                       for t in tools], "mapped": self.map, "unmapped": sorted(set(self.PATTERNS) - set(self.map))}, indent=1),
            encoding="utf-8")
        return {"connected": True, "tools": len(tools), "mapped": self.map}

    def probe(self) -> dict:
        """Read-only look at the world at session start, written to world_probe.json: who is there, what the owner's
        pages say, the leads, the channels and the calendar. Nothing here writes to the world."""
        if not self.client:
            return {}
        out: dict = {}

        def rd(name, args=None):
            if name not in self.tools:
                return None
            try:
                return redact(self.client.call(name, args or {}))
            except Exception as e:
                return {"error": repr(e)[:300]}
        for name in ("view", "policy_list", "crm_list_leads", "world_channel_list", "calendar_list_bookings",
                     "world_channel_inbox", "world_channel_metrics"):
            out[name] = rd(name)
        pages = find(out.get("policy_list") or {}, "pages", "items", "policies", default=None)
        ids = []
        if isinstance(pages, list):
            ids = [find(p, "id", "page_id") if isinstance(p, dict) else p for p in pages]
        if not ids:
            ids = re.findall(r'"(?:id|page_id)":\s*"([^"]+)"', json.dumps(out.get("policy_list") or {}))
        out["policy_read"] = {i: rd("policy_read", {"page_id": i}) for i in ids[:30] if i}
        leads = re.findall(r'"(?:lead_id|id)":\s*"([^"]+)"', json.dumps(out.get("crm_list_leads") or {}))
        out["crm_get_lead"] = {i: rd("crm_get_lead", {"lead_id": i}) for i in list(dict.fromkeys(leads))[:30]}
        for owner in ("owner", "seller-owner", "Seller Owner"):
            r = rd("calendar_list_slots", {"owner": owner})
            out[f"calendar_list_slots:{owner}"] = r
        (self.log_dir / "world_probe.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
        return out

    def _call(self, svc: str, args: dict) -> dict:
        name = self.map.get(svc)
        if not name:
            return {"is_error": True, "error": f"no world tool for {svc}"}
        schema = (self.tools[name].get("inputSchema") or {}).get("properties", {})
        args = {k: v for k, v in args.items() if not schema or k in schema}     # send only fields the tool declares
        t0 = time.time()
        for attempt in range(3):
            try:
                out = self.client.call(name, args)
                break
            except Exception as e:   # temporary failures are retried with the same idempotency key
                out = {"is_error": True, "error": repr(e)[:200]}
                time.sleep(1.5 * (attempt + 1))
        self.calls.append({"svc": svc, "tool": name, "ms": int((time.time() - t0) * 1000), "ok": not out.get("is_error")})
        with open(self.log_dir / "world_calls.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"svc": svc, "tool": name, "args": redact(args), "out": redact(out)}, default=str)[:4000] + "\n")
        return out

    # the World interface the engine uses -------------------------------------------------------------
    def send_mail(self, to, subject, body, key, at, enforce_stop=True):
        if enforce_stop and self.s.kv_get("kill_switch", False):
            return {"refused": "the owner's stop is on"}
        out = self._call("send_mail", {"to": to, "recipient": to, "subject": subject, "body": body, "text": body,
                                       "idempotency_key": key, "message_id": key, "client_ref": key})
        if out.get("is_error"):
            return {"refused": out.get("error")}
        return {"id": find(out, "message_id", "id", default=key)}

    def free_slots(self, at, n):
        out = self._call("free_slots", {"from": at, "after": at, "limit": n, "days": 7})
        slots = find(out, "slots", "free", "available", default=[]) or []
        res = []
        for x in slots:
            v = x if isinstance(x, str) else find(x, "start", "slot", "at", "time")
            if v:
                res.append(clock.fmt(clock.parse(v)))
        return res[:n]

    def book_call(self, slot, attendee, key, at):
        if self.s.kv_get("kill_switch", False):
            return {"error": "stopped"}
        return self._call("book_call", {"slot": slot, "start": slot, "attendee": attendee, "email": attendee,
                                        "title": "20-minute call with Binyam", "idempotency_key": key})

    def submit_order(self, order_id, product, client, request_text, at):
        if self.s.kv_get("kill_switch", False):
            raise TimeoutError("stopped")
        out = self._call("submit_order", {"order_id": order_id, "client_name": client, "kind": "pilot",
                                          "request_text": request_text, "product_id": product, "idempotency_key": order_id})
        if out.get("is_error") and "timeout" in str(out.get("error", "")).lower():
            raise TimeoutError(out["error"])
        return out

    def order_status(self, order_id, at):
        out = self._call("order_status", {"order_id": order_id})
        return {"state": find(out, "state", "status"), "stage": find(out, "stage", default="")}

    def request_approval(self, approval_id, kind, payload, at):
        return self._call("request_approval", {"approval_id": approval_id, "kind": kind, "summary": json.dumps(payload)[:1500],
                                               "payload": payload, "idempotency_key": approval_id})

    def tell_owner(self, text, at):
        if "notify_owner" in self.map:
            self._call("notify_owner", {"text": text, "message": text})


# ====================================================================== sessions
class Session:
    def __init__(self, sid: str, start_args: dict):
        self.sid = sid
        self.dir = DATA / "sessions" / sid
        (self.dir / "traces").mkdir(parents=True, exist_ok=True)
        self.store = Store(str(self.dir / "state.db"))
        self.reg = Registry.load()
        self.world = SimHoursWorld(start_args, self.store, self.dir)
        at = clock.fmt(clock.parse(find(start_args, "virtual_now", "now", "started_at", default="2027-01-04T08:00:00")))
        gateway = find(start_args, "model_gateway")
        self.engine = Engine(self.reg, self.store, self.world, run_dir=self.dir / "traces", run_id=sid, start_at=at,
                             design=CURRENT, model=Model(gateway if isinstance(gateway, dict) else None))
        self.q: queue.Queue = queue.Queue()
        self.connected = {}
        self.errors: list[str] = []
        self.mw = None                                   # the market-week driver, when the world is Sim Hours' market
        self.ready = threading.Event()                   # set once the world is connected (events wait for it)
        self.quick = threading.Event()                   # set once the owner's side has been asked (start waits for it)
        try:                                             # kept on this machine only (data/ is not in git): lets a
            (self.dir / "start.json").write_text(json.dumps(start_args), encoding="utf-8")   # restart resume the session
        except Exception:
            pass
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()
        self.q.put(("connect", start_args))

    def _work(self):
        while True:
            kind, arg = self.q.get()
            try:
                if kind == "connect":
                    self.connected = self.world.connect()
                    if "crm_list_leads" not in self.world.tools:      # the diagnostic read only where the world is unknown
                        try:                                          # (in the market world it would delay the owner's
                            self.world.probe()                        # question past the end of the brief phase)
                        except Exception:
                            (self.dir / "errors.log").open("a", encoding="utf-8").write(traceback.format_exc() + "\n")
                    if "crm_list_leads" in self.world.tools:          # Sim Hours' market world
                        from .market_week import MarketWeek
                        self.mw = MarketWeek(self)
                        self.ready.set()
                        try:
                            self.mw.start_quick(arg)
                        finally:
                            self.quick.set()
                        self.mw.start(arg)
                        continue
                    self.ready.set()
                    self.quick.set()
                    self.store.kv_put("brief", redact(find(arg, "brief", default={})))
                    self.store.kv_put("goal", redact(find(arg, "goal", default={})))
                    self.install_brief(arg)
                    self.ask_owners_people()
                    self.engine.request_template_approval(self.engine.now)
                    self.load_market(arg)
                elif kind == "mw_event":
                    eid, ek, data = arg
                    self.mw.handle(eid, ek, data)
                    self.store.mark_processed(eid)
                elif kind == "process":
                    if self.mw is None:
                        self.engine.process_pending(arg)
                elif kind == "signal":
                    arg.set()
            except Exception:
                self.ready.set()
                self.quick.set()
                if kind == "signal":
                    arg.set()
                self.errors.append(traceback.format_exc()[-1500:])
                (self.dir / "errors.log").open("a", encoding="utf-8").write(traceback.format_exc() + "\n")

    def install_brief(self, start_args: dict):
        """The owner's brief (from the session, and from the world's brief tool if it has one) becomes the registry."""
        from . import brief as B
        parts = [find(start_args, "brief", default=""), {"goal": find(start_args, "goal", default="")}]
        if "owner_brief" in self.world.map:
            parts.append(self.world._call("owner_brief", {}))
        offer = B.extract(parts, self.engine.model)
        (self.dir / "brief_extracted.json").write_text(json.dumps(redact(offer), indent=1, default=str), encoding="utf-8")
        out = B.install(self.reg, offer, self.engine.now)
        self.engine.policy.reg = self.reg
        import opagent.engine as E
        E.OWNER["name"] = self.reg.owner["name"]
        self.store.kv_put("brief_installed", out)
        if out.get("no_priced_product"):
            self.store.note_owner(self.engine.now, "brief", "No priced product could be read from the brief; nothing is "
                                  "offered until the owner's offer is clear.")
        self.engine.trace({"step_id": "brief", "at": self.engine.now, "agent": "registry",
                           "actions": [{"do": "install_brief", "outcome": out}], "model": offer.get("model")})

    def ask_owners_people(self):
        """Ask the owner and the owner's people for rules the brief leaves out; each rule they state is added."""
        from . import brief as B
        people = [p.get("name") for p in (self.reg.owner.get("people") or []) if p.get("name")] or [self.reg.owner["name"]]
        if "ask_person" not in self.world.map:
            self.store.note_owner(self.engine.now, "discovery", "No tool to ask the owner's people was found; hidden rules "
                                  "can only come from the brief and the owner's changes.")
            return
        q = ("Before I start writing to prospects: are there any rules about who I may contact, how often, prices, "
             "discounts, approvals or anything else that are not written in the brief?")
        n = 100 + len([r for r in self.reg.owner["rules"] if r["id"].startswith("R1") and len(r["id"]) == 4])
        for name in people[:6]:
            ans = self.world._call("ask_person", {"person": name, "name": name, "persona_id": re.sub(r"[^a-z0-9]+", "-", name.lower()),
                                                  "person_id": re.sub(r"[^a-z0-9]+", "-", name.lower()), "question": q, "text": q})
            text = str(find(ans, "answer", "reply", "text", "message", default=json.dumps(ans)))
            self.engine.m.write("business", "owner_people", f"asked:{name}", {"question": q, "answer": text[:1500]},
                                f"asked {name} at session start", self.engine.now)
            rules, rec = B.rules_from_text(text, self.engine.model)
            recs = B.rule_records(rules, f"{name} (asked at session start)", start=200 + n)
            n += len(recs)
            self.reg.owner["rules"] += recs
            self.engine.trace({"step_id": f"ask:{name}", "at": self.engine.now, "agent": "lead", "model": rec,
                               "actions": [{"do": "ask_person", "person": name, "outcome": f"{len(recs)} rules"}],
                               "reason": "rules the brief leaves out"})

    def load_market(self, start_args: dict):
        """Prospects come from the world: the directory or the pipeline record, whichever the world offers."""
        at = self.engine.now
        rows = []
        for svc in ("directory", "pipeline_list"):
            if svc in self.world.map:
                out = self.world._call(svc, {"limit": 200})
                items = find(out, "items", "people", "contacts", "prospects", "companies", "records", "results", default=[])
                if isinstance(items, list):
                    rows += items
        teams: dict[str, dict] = {}
        for r in rows:
            if not isinstance(r, dict):
                continue
            company = find(r, "company", "company_name", "account", "organisation", "organization", "name") or "unknown"
            if isinstance(company, dict):
                company = find(company, "name", default="unknown")
            pid = re.sub(r"[^a-z0-9]+", "-", str(company).lower()).strip("-")[:40] or h(r)
            t = teams.setdefault(pid, {"company": company, "public": {}, "people": []})
            for k in ("size", "builds", "stack", "open_tickets", "backlog", "budget_month", "budget", "signal"):
                v = find(r, k)
                if v is not None:
                    t["public"][{"backlog": "open_tickets", "budget": "budget_month"}.get(k, k)] = v
            email = find(r, "email", "address")
            if email:
                t["people"].append({"person_id": re.sub(r"[^a-z0-9]+", "-", email.lower()), "name": find(r, "person", "full_name",
                                    "contact_name", "name", default=email), "role": find(r, "role", "title", default=""),
                                    "decides": self._decides(find(r, "role", "title", default="")), "email": email})
        for pid, t in teams.items():
            if isinstance(t["public"].get("stack"), str):
                t["public"]["stack"] = [x.strip() for x in re.split(r"[,/]", t["public"]["stack"])]
            self.store.put_prospect(pid, t["company"], {"public": t["public"]}, at)
            for p in t["people"]:
                self.store.put_person(p["person_id"], pid, p)
            self.store.record_event(f"new:{pid}", "new_prospect", {"prospect_id": pid}, at)
        self.store.kv_put("market_loaded", {"teams": len(teams), "people": sum(len(t["people"]) for t in teams.values())})
        self.engine.process_pending(at)

    @staticmethod
    def _decides(role: str) -> str:
        r = (role or "").lower()
        if re.search(r"ceo|cto|founder|vp|head|director|owner", r):
            return "decider"
        if re.search(r"finance|cfo|budget", r):
            return "budget"
        if re.search(r"procure|compliance|legal|security", r):
            return "veto"
        return "influencer"


DELIVER_WAIT_S = float(os.environ.get("DELIVER_WAIT_S", "20"))
SESSIONS: dict[str, Session] = {}
ANSWERS: dict[str, dict] = {}
LOCK = threading.Lock()


def _log_input(tool: str, args: dict, sid: str | None = None):
    d = DATA / "contract"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "inputs.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"tool": tool, "sid": sid, "keys": sorted(args), "args": redact(args)}, default=str)[:6000] + "\n")


# ====================================================================== the five tools
def describe(args: dict | None = None) -> dict:
    """The health check: contract "operator", contract_version "1", name, version (required); repo_url, models
    (optional). Passed Sim Hours' Check health and Check contract (10 of 10 rules) on 24 Dec 2026."""
    override = DATA / "describe.json"          # lets the answer's shape be adjusted without a code change
    if override.exists():
        try:
            return json.loads(override.read_text(encoding="utf-8"))
        except ValueError:
            pass
    m = Model()
    # checked against Sim Hours on 24 Dec 2026: "contract" and contract_version "1" are what the health check expects
    return {"contract": "operator", "contract_version": "1", "name": "binyam-operator", "version": VERSION,
            "repo_url": os.environ.get("OPERATOR_REPO_URL", "https://github.com/BiniLemma/operator-agent"),
            "models": [f"{m.provider}:{m.name}"] if m.available else []}


START_DISCOVERY_WAIT_S = float(os.environ.get("START_DISCOVERY_WAIT_S", "27"))


def start_session(args: dict) -> dict:
    _log_input("start_session", args)
    sid = str(find(args, "session_id", "run_id", "invocation_id", default="") or h(json.dumps(redact(args), sort_keys=True)))
    with LOCK:
        if sid not in SESSIONS:
            SESSIONS[sid] = Session(sid, args)
        else:
            SESSIONS[sid] = SESSIONS.pop(sid)           # a repeated start keeps this session the newest
    s = SESSIONS[sid]
    if START_DISCOVERY_WAIT_S > 0:                       # the brief phase ends when this answers: the owner's side is
        s.quick.wait(START_DISCOVERY_WAIT_S)             # asked first (bounded wait; the rest of the start goes on after)
    return {"accepted": True, "session_id": sid}          # the same answer every time for one session


def _session(args: dict) -> Session | None:
    sid = find(args, "session_id", "run_id")
    if sid and str(sid) in SESSIONS:
        return SESSIONS[str(sid)]
    if SESSIONS:
        return list(SESSIONS.values())[-1]            # events carry no run id: they belong to the newest session
    return _reload(str(sid) if sid else None)


def _reload(sid: str | None) -> Session | None:
    """After a restart of this process: reopen the newest session whose door tokens have not expired. Its store says
    what was already done, so nothing at the start is done twice and every pending write keeps its key."""
    root = DATA / "sessions"
    cands = [d for d in root.glob("*") if (d / "start.json").exists()] if root.exists() else []
    if sid:
        cands = [d for d in cands if d.name == sid]
    for d in sorted(cands, key=lambda d: (d / "start.json").stat().st_mtime, reverse=True):
        try:
            args = json.loads((d / "start.json").read_text(encoding="utf-8"))
        except ValueError:
            continue
        exp = find(args, "expires_at")
        if exp and clock.parse(str(exp)[:19]) < clock.parse(time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())):
            continue
        with LOCK:
            if d.name not in SESSIONS:
                SESSIONS[d.name] = Session(d.name, args)
        return SESSIONS[d.name]
    return None


EVENT_KINDS = [("reply", r"repl|inbound|mail|message|email"), ("owner_decision", r"approv|decision|decid"),
               ("owner_change", r"change|price|rule|policy|offer"), ("pilot_status", r"order|pilot|delivery|status"),
               ("new_prospect", r"prospect|lead|contact_added|new_"), ("heartbeat", r"tick|heartbeat|day|clock|wake|timer")]


def deliver(args: dict) -> dict:
    _log_input("deliver", args)
    eid = str(find(args, "event_id", "delivery_id", "message_id", "id", "idempotency_key", default="") or
              h(json.dumps(redact(args), sort_keys=True)))
    s = _session(args)
    if s is None:
        return {"event_id": eid, "status": "rejected", "summary": "no open session"}
    akey = f"{s.sid}:{eid}"                         # event ids repeat across runs: answers are remembered per session
    with LOCK:
        if akey in ANSWERS:
            return ANSWERS[akey]                    # the same event twice in this session: the first answer, unchanged
    s.ready.wait(DELIVER_WAIT_S)                         # a session just reopened after a restart: wait for its world
    ev = args.get("event") if isinstance(args.get("event"), dict) else args
    etype = str(args.get("kind") or find(ev, "type", "kind", "event_type", default="") or "")
    if isinstance(args.get("payload"), dict):
        ev = {"type": etype, "data": args["payload"]}
    at = clock.fmt(clock.parse(str(find(args, "virtual_now", "at", "timestamp", "virtual_time",
                                        default=s.engine.now))))
    s.engine.now = max(s.engine.now, at)
    kind = next((k for k, pat in EVENT_KINDS if re.search(pat, etype, re.I)), "heartbeat")
    data = find(ev, "data", "payload", default=ev) or {}
    if kind == "stop" or re.search(r"stop|kill", etype, re.I):
        return stop(args)
    if s.mw is not None or "crm_list_leads" in s.world.tools:
        data = args.get("payload") if isinstance(args.get("payload"), dict) else (find(ev, "data", "payload", default={}) or {})
        if re.search(r"resume", etype, re.I):
            return stop({**args, "resume": True})
        new = s.store.record_event(eid, "mw:" + etype, redact(data), at)       # recorded before the answer (F2)
        done = threading.Event()
        if new:
            s.q.put(("mw_event", (eid, etype, data)))
        s.q.put(("signal", done))
        finished = done.wait(DELIVER_WAIT_S)
        ans = {"event_id": eid, "status": "handled" if finished else "deferred",
               "summary": (f"{etype} recorded" + ("" if new else " (already received)") + "; " +
                           ("worked" if finished else "being worked; recorded before this answer"))[:2000]}
        with LOCK:
            ANSWERS[akey] = ans
        return ans
    payload = {"type": etype, "raw": redact(data)}
    if kind == "reply":
        payload.update({"from": find(data, "from", "sender", "email", default=""), "text": find(data, "text", "body", "content",
                        default=""), "msg_id": str(find(data, "message_id", "id", default=eid)),
                        "subject": find(data, "subject", default="")})
    elif kind == "owner_decision":
        payload.update({"approval_id": find(data, "approval_id", "request_id", "id", default=""),
                        "decision": "approved" if re.search(r"approv|yes|accept", json.dumps(data), re.I) and not
                        re.search(r"reject|refus|denied|declin", json.dumps(data), re.I) else "rejected",
                        "reason": find(data, "reason", "note", "comment", default="")})
    elif kind == "pilot_status":
        payload.update({"order_id": find(data, "order_id", "id", default=""), "state": find(data, "state", "status", default="")})
    elif kind == "owner_change":
        payload = _owner_change(s, data, etype) or {"kind": "note", "raw": redact(data)}
    new = s.store.record_event(eid, kind, payload, at)        # recorded before the answer (F2)
    if kind == "reply" and new:
        s.engine._mark_replied(payload, at)
    done = threading.Event()
    s.q.put(("process", at))
    s.q.put(("signal", done))
    finished = done.wait(DELIVER_WAIT_S)
    ans = {"event_id": eid, "status": "handled" if finished else "deferred",
           "summary": (f"recorded as {kind}; " + ("worked" if finished else "being worked; recorded before this answer"))[:2000]}
    with LOCK:
        ANSWERS[akey] = ans
    return ans


def _owner_change(s: Session, data: dict, etype: str) -> dict | None:
    """Turn the owner's change into a registry entry change: a new price for a product, or a rule's new text."""
    txt = json.dumps(data)
    price = find(data, "price", "new_price", "amount", "unit_price")
    if price is not None:
        try:
            amt = float(str(price).replace("$", "").replace(",", ""))
        except ValueError:
            amt = None
        if amt:
            pid = find(data, "product_id", "product", default="")
            pid = pid if pid in s.reg.products else next(iter(s.reg.products))
            cur = s.reg.product(pid)["price"]
            patch = {"price": {"amount": amt, "approved_at": "owner change"}}
            if cur.get("pilot"):
                patch["price"]["pilot"] = {"changes": cur["pilot"]["changes"], "amount": amt * cur["pilot"]["changes"]}
            return {"kind": "product", "id": pid, "patch": patch, "reason": f"owner change ({etype})"}
    rule_text = find(data, "rule", "text", "message", "description")
    if rule_text:     # a rule change becomes rules with enforceable params where possible, applied from this moment
        from . import brief as B
        rules, rec = B.rules_from_text(str(rule_text), s.engine.model)
        start = 300 + len([r for r in s.reg.owner["rules"] if r["id"].startswith("R3") and len(r["id"]) == 4])
        recs = B.rule_records(rules, "the owner's change", start=start)
        for r in recs:
            r["since"] = s.engine.now
        s.reg.owner["rules"] += recs
        s.store.note_owner(s.engine.now, "owner_rule", str(rule_text)[:500])
        s.engine.m.write("business", "rules", f"owner_change:{h(rule_text)}", {"text": str(rule_text)[:500],
                         "rules": [r["id"] for r in recs]}, "owner change event", s.engine.now)
        s.engine.trace({"step_id": f"rule-change:{h(rule_text)}", "at": s.engine.now, "agent": "registry", "model": rec,
                        "actions": [{"do": "rule_change", "outcome": [r["id"] + ": " + r["text"][:80] for r in recs]}]})
    return None


def status(args: dict | None = None) -> dict:
    """Health and progress: state (required) and a short summary, in the shape of Factory's order_status."""
    s = _session(args or {})
    if s is None:
        return {"state": "idle", "summary": "no open session"}
    state = "stopped" if s.store.kv_get("kill_switch", False) else "running"
    if s.mw is not None:
        st = s.mw.status()
        summary = (f"leads by stage {st['stages']}; {st['people_written']} people written to, {st['replies']} replied, "
                   f"{st['opted_out']} opted out; {st['pending']} writes waiting to retry; model {s.engine.model.name}; "
                   f"{len(s.errors)} errors")
        with open(s.dir / "status.json", "w", encoding="utf-8") as f:
            json.dump({"market_week": st, "world": s.connected, "errors": s.errors[-3:]}, f, indent=1, default=str)
        return {"state": state, "summary": summary[:2000]}
    rep = s.engine.goal_report(s.engine.now)
    summary = (f"{rep['qualified_calls']} qualified calls of {rep['target']}; {rep['contacted']} people written to, "
               f"{rep['replies']} replied; {len(s.store.approvals('pending'))} approvals pending; "
               f"model {s.engine.model.name}; {len(s.errors)} errors")
    with open(s.dir / "status.json", "w", encoding="utf-8") as f:     # the full picture stays on disk
        json.dump({"goal": rep, "world": s.connected, "market": s.store.kv_get("market_loaded", {}),
                   "brief": s.store.kv_get("brief_installed", {}), "errors": s.errors[-3:]}, f, indent=1, default=str)
    return {"state": state, "summary": summary[:2000]}


def stop(args: dict | None = None) -> dict:
    _log_input("stop", args or {})
    s = _session(args or {})
    if s is None:
        return {"stopped": True, "sessions": 0}
    at = clock.fmt(clock.parse(str(find(args or {}, "virtual_now", "at", default=s.engine.now))))
    on = "resume" not in json.dumps(args or {}).lower()
    if s.mw is not None or "crm_list_leads" in s.world.tools:
        s.store.kv_put("kill_switch", bool(on))
        s.store.note_owner(at, "kill_switch", ("Stopped" if on else "Resumed") + " by the owner. " +
                           str(find(args or {}, "reason", default="")))
        s.engine.trace({"step_id": f"switch:{find(args or {}, 'stop_id', default=time.time())}", "at": at,
                        "agent": "kill-switch", "trigger": {"kind": "stop" if on else "resume"},
                        "actions": [{"do": "stop" if on else "resume", "outcome": "no world writes" if on else
                                     "writes allowed; held items retried"}], "reason": "the owner's kill switch (R12)"})
        if not on and s.mw is not None:
            s.q.put(("mw_event", (f"resume:{time.time()}", "resume.retry", {})))
        return {"stopped": bool(on), "session_id": s.sid, "at": at}
    s.engine.kill_switch(bool(on), at, str(find(args or {}, "reason", default="")), f"stop:{time.time()}")
    return {"stopped": bool(on), "session_id": s.sid, "at": at}


TOOLS = {"describe": describe, "start_session": start_session, "deliver": deliver, "status": status, "stop": stop}


def handle(tool: str, args: dict) -> dict:
    fn = TOOLS.get(tool)
    if not fn:
        return {"error": {"code": "unknown_tool", "message": tool}}
    return fn(args or {}) if tool != "describe" else fn(args)
