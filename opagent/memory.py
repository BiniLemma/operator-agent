"""Memory in three scopes, each entry with its source, its time and what replaced it.

Scopes:
  prospect:<prospect_id> / person:<person_id>  what a team or person said, asked for, whether they want to hear from us
  work                                          what the system sent, what is open, what it promised (commitments)
  business                                      the offer, prices and rules as the system last read them, and their owner

Shared facts (prices, the offer, the rules) are NOT answered from memory: agents read them from the registry at the
step that uses them. The business scope only records which version was read and when, so a later reader can see
that something changed.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .store import Store


class Memory:
    def __init__(self, store: Store):
        self.s = store

    # ------------------------------------------------------------------ write / replace / forget
    def write(self, scope: str, subject: str, key: str, value: Any, source: str, at: str) -> int:
        """Write an entry. If a live entry with the same scope, subject and key exists with a different value, the new
        entry replaces it (the old one is kept, pointing to its replacement). The same value again is a no-op."""
        cur = self.current(scope, subject, key)
        if cur is not None and cur["value"] == value:
            return cur["id"]
        new_id = self.s.x("INSERT INTO memory(scope,subject,key,value,source,at) VALUES(?,?,?,?,?,?)", scope, subject, key,
                          json.dumps(value), source, at)
        if cur is not None:
            self.s.x("UPDATE memory SET replaced_by=? WHERE id=?", new_id, cur["id"])
        return new_id

    def forget(self, scope: str, subject: str, at: str, keep_keys: tuple[str, ...] = ()) -> int:
        """Forget every live entry about a subject, except the keys that must stay for a rule to hold (the opt-out
        suppression record). The values are erased, not just hidden."""
        rows = self.s.q("SELECT id, key FROM memory WHERE scope=? AND subject=? AND forgotten=0", scope, subject)
        n = 0
        for r in rows:
            if r["key"] in keep_keys:
                continue
            self.s.x("UPDATE memory SET forgotten=1, forgotten_at=?, value='null', source='forgotten on request' WHERE id=?",
                     at, r["id"])
            n += 1
        return n

    # ------------------------------------------------------------------ read
    def current(self, scope: str, subject: str, key: str):
        r = self.s.one("SELECT * FROM memory WHERE scope=? AND subject=? AND key=? AND replaced_by IS NULL AND forgotten=0 "
                       "ORDER BY id DESC LIMIT 1", scope, subject, key)
        if not r:
            return None
        d = dict(r)
        d["value"] = json.loads(d["value"])
        return d

    def get(self, scope: str, subject: str, key: str, default=None):
        c = self.current(scope, subject, key)
        return c["value"] if c else default

    def live(self, scope: str, subject: str) -> list[dict]:
        rows = self.s.q("SELECT * FROM memory WHERE scope=? AND subject=? AND replaced_by IS NULL AND forgotten=0 ORDER BY id",
                        scope, subject)
        out = []
        for r in rows:
            d = dict(r)
            d["value"] = json.loads(d["value"])
            out.append(d)
        return out

    def history(self, scope: str, subject: str, key: str) -> list[dict]:
        return [dict(r) for r in self.s.q("SELECT * FROM memory WHERE scope=? AND subject=? AND key=? ORDER BY id", scope,
                                          subject, key)]

    # ------------------------------------------------------------------ commitments (never compacted)
    def commit(self, person_id: str, text: str, at: str, source: str) -> int:
        key = "commitment:" + hashlib.sha1(text.encode()).hexdigest()[:10]
        return self.write("work", person_id, key, {"text": text, "open": True, "made_at": at}, source, at)

    def commitments(self, person_id: str, open_only: bool = True) -> list[dict]:
        out = [e for e in self.live("work", person_id) if e["key"].startswith("commitment:")]
        return [e for e in out if e["value"].get("open")] if open_only else out

    def close_commitment(self, person_id: str, key: str, at: str, source: str) -> None:
        c = self.current("work", person_id, key)
        if c:
            self.write("work", person_id, key, {**c["value"], "open": False, "closed_at": at}, source, at)

    # ------------------------------------------------------------------ snapshot (memory/ at the end of each week)
    def snapshot(self) -> dict:
        rows = self.s.q("SELECT * FROM memory ORDER BY id")
        out: dict[str, dict] = {}
        for r in rows:
            d = dict(r)
            d["value"] = json.loads(d["value"]) if d["value"] else None
            out.setdefault(d["scope"], {}).setdefault(d["subject"], []).append(
                {k: d[k] for k in ("id", "key", "value", "source", "at", "replaced_by", "forgotten", "forgotten_at")})
        return out


def compact_thread(thread: list[dict], keep_last: int = 4) -> dict:
    """Compaction: older messages become one line each (who, when, gist); the last few stay whole. Commitments are not
    taken from here: they live in work memory and are always added to the context separately, so compaction can never
    drop one."""
    if len(thread) <= keep_last:
        return {"summary": [], "recent": thread}
    older, recent = thread[:-keep_last], thread[-keep_last:]
    summary = []
    for m in older:
        gist = " ".join(m["body"].split())[:90]
        summary.append(f"{m['at']} {m['direction']}: {gist}")
    return {"summary": summary, "recent": recent}
