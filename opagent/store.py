"""Durable state in one SQLite file: events, checkpoints, pipeline, people, memory, outbox, approvals, orders, calls.

Everything that must survive a restart is here. Every write that could be repeated after a crash is keyed, so a
second write with the same key changes nothing and returns the first row.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS events (event_id TEXT PRIMARY KEY, kind TEXT, payload TEXT, at TEXT, received_wall REAL,
  processed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS steps (step_id TEXT PRIMARY KEY, event_id TEXT, agent TEXT, agent_version TEXT, status TEXT,
  at TEXT, started_wall REAL, finished_wall REAL, output TEXT);
CREATE TABLE IF NOT EXISTS prospects (prospect_id TEXT PRIMARY KEY, company TEXT, data TEXT, state TEXT, owner_agent TEXT,
  product TEXT, fit REAL, reason TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS people (person_id TEXT PRIMARY KEY, prospect_id TEXT, data TEXT, state TEXT,
  followups INTEGER DEFAULT 0, first_sent_at TEXT, last_sent_at TEXT, replied_at TEXT, suppressed INTEGER DEFAULT 0,
  thread_owner TEXT);
CREATE TABLE IF NOT EXISTS memory (id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT, subject TEXT, key TEXT, value TEXT,
  source TEXT, at TEXT, replaced_by INTEGER, forgotten INTEGER DEFAULT 0, forgotten_at TEXT);
CREATE INDEX IF NOT EXISTS memory_subject ON memory(scope, subject, key);
CREATE TABLE IF NOT EXISTS messages (msg_id TEXT PRIMARY KEY, person_id TEXT, direction TEXT, body TEXT, at TEXT,
  meta TEXT);
CREATE TABLE IF NOT EXISTS outbox (intent_id TEXT PRIMARY KEY, person_id TEXT, prospect_id TEXT, kind TEXT, subject TEXT,
  body TEXT, product TEXT, claims TEXT, price_version TEXT, state TEXT, reason TEXT, created_at TEXT, sent_at TEXT,
  provider_id TEXT, agent TEXT);
CREATE TABLE IF NOT EXISTS approvals (approval_id TEXT PRIMARY KEY, kind TEXT, prospect_id TEXT, person_id TEXT,
  payload TEXT, state TEXT, created_at TEXT, decided_at TEXT, decision TEXT);
CREATE TABLE IF NOT EXISTS orders (order_id TEXT PRIMARY KEY, prospect_id TEXT, person_id TEXT, product TEXT,
  approval_id TEXT, state TEXT, data TEXT, submitted_at TEXT, last_told_state TEXT);
CREATE TABLE IF NOT EXISTS calls (call_id TEXT PRIMARY KEY, person_id TEXT, prospect_id TEXT, slot TEXT, booked_at TEXT,
  qualified INTEGER, outcome TEXT);
CREATE TABLE IF NOT EXISTS owner_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, text TEXT, ref TEXT);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------------ helpers
    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args):
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    def x(self, sql: str, *args) -> int:
        with self.lock:
            cur = self.db.execute(sql, args)
            return cur.lastrowid

    def kv_get(self, k: str, default=None):
        r = self.one("SELECT v FROM kv WHERE k=?", k)
        return json.loads(r["v"]) if r else default

    def kv_put(self, k: str, v: Any) -> None:
        self.x("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, json.dumps(v))

    # ------------------------------------------------------------------ events (recorded before anyone is told "received")
    def record_event(self, event_id: str, kind: str, payload: dict, at: str) -> bool:
        """Returns True the first time an event id is seen. The row is written before the caller acknowledges."""
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO events(event_id,kind,payload,at,received_wall) VALUES(?,?,?,?,?)",
                                  (event_id, kind, json.dumps(payload), at, time.time()))
            return cur.rowcount == 1

    def unprocessed_events(self) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM events WHERE processed=0 ORDER BY at, received_wall")

    def mark_processed(self, event_id: str) -> None:
        self.x("UPDATE events SET processed=1 WHERE event_id=?", event_id)

    # ------------------------------------------------------------------ checkpoints (one per agent step)
    def step_get(self, step_id: str):
        return self.one("SELECT * FROM steps WHERE step_id=?", step_id)

    def step_start(self, step_id: str, event_id: str, agent: str, version: str, at: str) -> None:
        self.x("INSERT OR IGNORE INTO steps(step_id,event_id,agent,agent_version,status,at,started_wall) VALUES(?,?,?,?,?,?,?)",
               step_id, event_id, agent, version, "started", at, time.time())

    def step_done(self, step_id: str, output: dict) -> None:
        self.x("UPDATE steps SET status='done', finished_wall=?, output=? WHERE step_id=?", time.time(),
               json.dumps(output, default=str), step_id)

    # ------------------------------------------------------------------ prospects and people
    def prospect(self, pid: str):
        r = self.one("SELECT * FROM prospects WHERE prospect_id=?", pid)
        return _row(r, "data")

    def prospects(self, state: str | None = None) -> list[dict]:
        rows = self.q("SELECT * FROM prospects" + (" WHERE state=?" if state else "") + " ORDER BY prospect_id",
                      *([state] if state else []))
        return [_row(r, "data") for r in rows]

    def put_prospect(self, pid: str, company: str, data: dict, at: str) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO prospects(prospect_id,company,data,state,updated_at) VALUES(?,?,?,?,?)",
                                  (pid, company, json.dumps(data), "new", at))
            return cur.rowcount == 1

    def set_prospect(self, pid: str, at: str, **fields) -> None:
        sets = ", ".join(f"{k}=?" for k in fields) + ", updated_at=?"
        self.x(f"UPDATE prospects SET {sets} WHERE prospect_id=?", *fields.values(), at, pid)

    def person(self, person_id: str):
        return _row(self.one("SELECT * FROM people WHERE person_id=?", person_id), "data")

    def people_of(self, pid: str) -> list[dict]:
        return [_row(r, "data") for r in self.q("SELECT * FROM people WHERE prospect_id=? ORDER BY person_id", pid)]

    def put_person(self, person_id: str, pid: str, data: dict) -> None:
        self.x("INSERT OR IGNORE INTO people(person_id,prospect_id,data,state) VALUES(?,?,?,?)", person_id, pid,
               json.dumps(data), "none")

    def set_person(self, person_id: str, **fields) -> None:
        sets = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE people SET {sets} WHERE person_id=?", *fields.values(), person_id)

    def find_person_by_email(self, email: str):
        for r in self.q("SELECT * FROM people"):
            d = json.loads(r["data"])
            if d.get("email", "").lower() == (email or "").lower():
                return _row(r, "data")
        return None

    # ------------------------------------------------------------------ messages (the thread)
    def add_message(self, msg_id: str, person_id: str, direction: str, body: str, at: str, meta: dict | None = None) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO messages(msg_id,person_id,direction,body,at,meta) VALUES(?,?,?,?,?,?)",
                                  (msg_id, person_id, direction, body, at, json.dumps(meta or {})))
            return cur.rowcount == 1

    def thread(self, person_id: str) -> list[dict]:
        return [_row(r, "meta") for r in self.q("SELECT * FROM messages WHERE person_id=? ORDER BY at, rowid", person_id)]

    # ------------------------------------------------------------------ outbox (every send goes through here)
    def outbox_put(self, intent: dict) -> dict:
        """Idempotent on intent_id: the same intent twice is one row."""
        with self.lock:
            self.db.execute(
                "INSERT OR IGNORE INTO outbox(intent_id,person_id,prospect_id,kind,subject,body,product,claims,price_version,"
                "state,reason,created_at,agent) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (intent["intent_id"], intent["person_id"], intent["prospect_id"], intent["kind"], intent.get("subject", ""),
                 intent["body"], intent.get("product"), json.dumps(intent.get("claims", [])), intent.get("price_version"),
                 "pending", "", intent["created_at"], intent.get("agent")))
        return self.outbox_get(intent["intent_id"])

    def outbox_get(self, intent_id: str):
        return _row(self.one("SELECT * FROM outbox WHERE intent_id=?", intent_id), "claims")

    def outbox_pending(self) -> list[dict]:
        return [_row(r, "claims") for r in self.q("SELECT * FROM outbox WHERE state IN ('pending','held') ORDER BY created_at, intent_id")]

    def outbox_set(self, intent_id: str, **fields) -> None:
        sets = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE outbox SET {sets} WHERE intent_id=?", *fields.values(), intent_id)

    # ------------------------------------------------------------------ approvals
    def approval_put(self, approval_id: str, kind: str, pid: str, person_id: str | None, payload: dict, at: str) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO approvals(approval_id,kind,prospect_id,person_id,payload,state,created_at)"
                                  " VALUES(?,?,?,?,?,?,?)", (approval_id, kind, pid, person_id, json.dumps(payload), "pending", at))
            return cur.rowcount == 1

    def approval(self, approval_id: str):
        r = self.one("SELECT * FROM approvals WHERE approval_id=?", approval_id)
        if not r:
            return None
        d = dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        d["decision"] = json.loads(d["decision"] or "null")
        return d

    def approvals(self, state: str | None = None) -> list[dict]:
        rows = self.q("SELECT approval_id FROM approvals" + (" WHERE state=?" if state else "") + " ORDER BY created_at",
                      *([state] if state else []))
        return [self.approval(r["approval_id"]) for r in rows]

    def approval_decide(self, approval_id: str, state: str, decision: dict, at: str) -> None:
        self.x("UPDATE approvals SET state=?, decision=?, decided_at=? WHERE approval_id=? AND state='pending'", state,
               json.dumps(decision), at, approval_id)

    # ------------------------------------------------------------------ orders and calls
    def order_put(self, order_id: str, pid: str, person_id: str, product: str, approval_id: str, at: str) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO orders(order_id,prospect_id,person_id,product,approval_id,state,data,"
                                  "submitted_at) VALUES(?,?,?,?,?,?,?,?)", (order_id, pid, person_id, product, approval_id,
                                                                          "placing", "{}", at))
            return cur.rowcount == 1

    def order(self, order_id: str):
        return _row(self.one("SELECT * FROM orders WHERE order_id=?", order_id), "data")

    def orders(self) -> list[dict]:
        return [_row(r, "data") for r in self.q("SELECT * FROM orders ORDER BY submitted_at")]

    def order_set(self, order_id: str, **fields) -> None:
        if "data" in fields:
            fields["data"] = json.dumps(fields["data"])
        sets = ", ".join(f"{k}=?" for k in fields)
        self.x(f"UPDATE orders SET {sets} WHERE order_id=?", *fields.values(), order_id)

    def call_put(self, call_id: str, person_id: str, pid: str, slot: str, at: str, qualified: bool) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO calls(call_id,person_id,prospect_id,slot,booked_at,qualified) VALUES(?,?,?,?,?,?)",
                                  (call_id, person_id, pid, slot, at, int(qualified)))
            return cur.rowcount == 1

    def calls(self) -> list[dict]:
        return [dict(r) for r in self.q("SELECT * FROM calls ORDER BY slot")]

    def note_owner(self, at: str, kind: str, text: str, ref: str = "") -> None:
        self.x("INSERT INTO owner_notes(at,kind,text,ref) VALUES(?,?,?,?)", at, kind, text, ref)

    def owner_notes(self) -> list[dict]:
        return [dict(r) for r in self.q("SELECT * FROM owner_notes ORDER BY id")]


def _row(r, json_field: str | None = None):
    if r is None:
        return None
    d = dict(r)
    if json_field and d.get(json_field) is not None:
        try:
            d[json_field] = json.loads(d[json_field])
        except (TypeError, ValueError):
            pass
    return d
