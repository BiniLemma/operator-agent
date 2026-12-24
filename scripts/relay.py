"""Run the operator agent behind Sim Hours' relay (no public URL needed).

  export RELAY_URL="https://<sim hours host>/api/mcp/relay"     # from the connect snippet shown at registration
  read -s RELAY_KEY && export RELAY_KEY                          # the relay key (swrelay.v1....), typed, never saved
  python scripts/relay.py

Loop (Sim Hours' relay rules): endpoint_inbox_next (long poll) -> endpoint_inbox_ack -> work -> endpoint_reply.
The first reply to a message_id wins; an item already answered is answered again from the stored answer.
"""
import json
import os
import pathlib
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from opagent import frontdoor  # noqa: E402
from opagent.mcp_client import MCPClient  # noqa: E402

DONE = frontdoor.DATA / "relay-answers.jsonl"


def load_done() -> dict:
    out = {}
    if DONE.exists():
        for line in DONE.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
                out[d["message_id"]] = d["output"]
            except (ValueError, KeyError):
                pass
    return out


_CODE = {"mtime": 0.0}


def maybe_reload():
    """Reload the agent's code when a file in opagent/ changed (after a git pull), keeping open sessions."""
    import importlib
    import opagent
    pkg = pathlib.Path(opagent.__file__).parent
    newest = max(p.stat().st_mtime for p in pkg.glob("*.py"))
    if _CODE["mtime"] and newest > _CODE["mtime"]:
        keep = (frontdoor.SESSIONS, frontdoor.ANSWERS)
        for name in sorted(n for n in list(sys.modules) if n.startswith("opagent.") and n != "opagent.frontdoor"):
            importlib.reload(sys.modules[name])
        importlib.reload(frontdoor)
        frontdoor.SESSIONS.update(keep[0])
        frontdoor.ANSWERS.update(keep[1])
        print("code changed: reloaded the agent", flush=True)
    _CODE["mtime"] = newest


def answer(item: dict) -> dict:
    maybe_reload()
    kind = item.get("kind")
    if kind == "health":
        return frontdoor.describe()
    if kind == "call":
        return frontdoor.handle(item.get("tool", ""), item.get("args") or {})
    if kind == "webhook":
        body = item.get("body") or {}
        return frontdoor.deliver({"event_id": item.get("webhook_id"), "event": {"type": item.get("type") or body.get("type"),
                                  "data": body.get("data", body)}, "virtual_now": body.get("timestamp")}) and {}
    if kind == "probe":
        return {"status": 200, "body": frontdoor.status()}
    return {}


def worker(client: MCPClient, done: dict, lock: threading.Lock):
    while True:
        try:
            res = client.call("endpoint_inbox_next", {"wait_s": 20})
        except Exception as e:
            print("poll failed:", repr(e)[:200], flush=True)
            time.sleep(5)
            continue
        item = (res or {}).get("item")
        if not item:
            continue
        mid = item["message_id"]
        try:
            client.call("endpoint_inbox_ack", {"message_id": mid})
        except Exception as e:
            print("ack failed:", repr(e)[:120], flush=True)
        with lock:
            prev = done.get(mid)
        t0 = time.time()
        try:
            out = prev if prev is not None else answer(item)
            reply = {"message_id": mid, "output": out}
        except Exception as e:
            reply = {"message_id": mid, "error": {"code": "internal_error"}}
            print("handler failed:", repr(e)[:300], flush=True)
            out = None
        if out is not None and prev is None:
            with lock:
                done[mid] = out
                with open(DONE, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"message_id": mid, "output": out}, default=str) + "\n")
        try:
            r = client.call("endpoint_reply", reply)
            print(f"{item.get('kind')}:{item.get('tool', '')} {mid[:8]} -> {r.get('status')} ({time.time() - t0:.2f}s)", flush=True)
        except Exception as e:
            print("reply failed:", repr(e)[:200], flush=True)


def main():
    url, key = os.environ.get("RELAY_URL"), os.environ.get("RELAY_KEY")
    if not url or not key:
        sys.exit("Set RELAY_URL and RELAY_KEY first (see the top of this file).")
    frontdoor.DATA.mkdir(parents=True, exist_ok=True)
    done, lock = load_done(), threading.Lock()
    print(f"operator agent {frontdoor.VERSION} polling the relay", flush=True)
    threads = []
    for _ in range(3):                                  # at most 4 long polls may be open per endpoint
        c = MCPClient(url, {"Authorization": f"Bearer {key}"}, timeout=40)
        t = threading.Thread(target=worker, args=(c, done, lock), daemon=True)
        t.start()
        threads.append(t)
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
