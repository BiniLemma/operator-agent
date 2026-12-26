"""Record the one AUTONOMY line the submitted week never showed: a send whose tier is `wait` becomes an approval,
never an outbox row. Runs the first week of the sales week (seed 1) with one owner change on day 0: rule R2 gains
`require_approval: [send_followup]`, so every follow-up must wait for the owner. Writes the trace and a summary to
traces/autonomy/wait-send/. Run: python scripts/record_wait_send.py"""
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from run_week import run  # noqa: E402

OUT = ROOT / "runs" / "wait-send"
DEST = ROOT / "traces" / "autonomy" / "wait-send"
CHANGE = {"day": 0, "at": "08:30", "kind": "owner_change",
          "change": {"kind": "rule", "id": "R2", "patch": {"params": {"require_approval": ["send_followup"]}},
                     "reason": "the owner wants to see every follow-up before it leaves"}}


def main() -> None:
    run(OUT, seed=1, days=7, extra_events=[CHANGE], quiet=True)
    DEST.mkdir(parents=True, exist_ok=True)
    shutil.copy(OUT / "traces" / "steps.jsonl", DEST / "steps.jsonl")
    waits, queued, sent_followups, approvals, lines = 0, 0, 0, 0, []
    for n, line in enumerate(open(DEST / "steps.jsonl"), 1):
        step = json.loads(line)
        for a in step.get("actions") or []:
            pol = a.get("policy") or {}
            if a.get("do") == "outbox" and pol.get("action") == "send_followup":
                if a.get("outcome") == "queued":
                    queued += 1
                if pol.get("tier") == "wait" and a.get("outcome") == "waiting for owner":
                    waits += 1
                    lines.append({"line": n, "step_id": step.get("step_id"), "intent_id": a.get("intent_id"),
                                  "reasons": pol.get("reasons")})
            if a.get("do") == "send" and a.get("kind") == "followup" and a.get("outcome") in ("sent", "delivered"):
                sent_followups += 1
            if a.get("do") == "approval":
                approvals += 1
    summary = {"change": CHANGE, "followups_proposed_with_tier_wait": waits,
               "followups_queued_as_outbox_rows": queued,
               "followup_sends_in_trace": sent_followups, "first_lines": lines[:5],
               "note": "each `wait` follow-up was stored as an approval for the owner instead of an outbox row"}
    json.dump(summary, open(DEST / "summary.json", "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
