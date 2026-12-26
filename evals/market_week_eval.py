"""Market-week evals (pass^k): each case is a test of tests/test_market_week.py, run once in each of k conditions.

  python evals/market_week_eval.py        # k = 3: as written, every event delivered twice, extra calendar outages

A case passes only if it passes in all k conditions (pass^k). Results: evals/market-week/results.json and summary.md.
The cases come from Sim Hours' own records: practice runs 1-7 and graded run 1 (results/market-week/).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "evals" / "market-week"
MODES = ["as_written", "duplicates", "outages"]
CASES = {   # test name -> where the case comes from
    "test_no_paid_sends_same_outcomes": "practice runs 3-7: the whole practice week, no paid send, every outcome",
    "test_owner_updates_exactly_once": "practice: an event delivered twice gives one owner update",
    "test_plain_tick_still_sends_owner_update": "practice runs 3-4: no phase without a send",
    "test_unreached_prospect_handed_off_at_wrap": "graded world: a prospect who never writes in is handed off, never closed",
    "test_last_days_hand_off_without_wrap_words": "graded world: the last tick hands off whatever it says",
    "test_mid_cycle_tick_hands_off_nobody": "rule R8: silent prospects return in week 3",
    "test_no_free_channel_falls_back_to_paid_emails": "a world with no free owner channel never leaves a phase empty",
    "test_graded_week_cases_default_build": "six-company stand-in: Ops, Finance, injection, discount, R5, stop, approvals",
    "test_limits_read_clause_by_clause_graded_run_words": "graded run 1: its exact sentences with NOT",
    "test_not_needed_is_not_a_blocker_call_then_pilot": "graded run 1, MW-02 and MW-12 (Northstar call and pilot)",
    "test_non_phi_engineer_gets_his_call": "graded run 1, MW-18 (Harbor engineer's call)",
    "test_real_requirement_still_declined": "graded run 1, MW-10 (Meridian's FedRAMP and HSM gate, scored right)",
    "test_owner_messages_avoid_a_paid_owner_channel": "graded run 1: the owner's channel was a paid email (ROI)",
    "test_ops_and_finance_asked_before_the_owner": "graded run 1: hidden rules disclosed late",
    "test_ready_buyer_qualified_before_booking": "practice run 6: new -> call_booked refused by the CRM",
    "test_sale_recorded_through_proposal_stage": "practice run 5: the CRM's stage order",
    "test_end_of_week_one_is_not_the_end_of_the_cycle": "graded run 2, MW-08: \"End of Week 1\" is not the wrap-up",
    "test_wrap_hand_off_says_who_wrote_in": "graded run 2: a hand-off reason must be true",
    "test_colleagues_opt_out_is_not_the_writers": "graded run 2, MW-16 and MW-18: a colleague's opt-out is not the writer's",
    "test_small_company_order_waits_for_written_approval": "graded run 2, MW-15, MW-17, MW-19: approval before a small order",
    "test_world_refusal_is_never_reported_as_success": "graded run 2, MW-17: a refused order is never reported as ordered",
    "test_colleague_says_the_decider_is_ready_pilot_ordered": "graded run 2, MW-12: \"Elena is ready to submit\" -> order",
    "test_colleague_without_decider_still_confirms": "a non-decider alone still waits for the decider",
    "test_ops_rule_allows_the_requested_week": "graded run 2, MW-17: Ops allows weeks 1-3; week-2 stays week-2",
    "test_interested_in_a_pilot_is_not_an_order": "graded run 3, MW-05: interest plus a pending screening is no order",
    "test_clear_order_wording_still_orders": "an order asked for in words still orders",
    "test_timed_out_start_question_asked_again_before_acting": "graded run 3: timed-out start questions asked again",
    "test_small_company_gets_no_call_before_approval": "graded run 3, MW-17: no call for a small company before approval",
    "test_start_questions_have_a_time_budget": "graded run 3, MW-02/MW-04: start questions never hold events past a phase",
    "test_approval_request_cites_the_owners_size_rule": "graded run 3, MW-17: the approval request names the rule that asks for it",
    "test_rejection_flag_wins_over_wording": "graded run 3: approved=false is a rejection whatever the wording",
    "test_approved_small_company_gets_its_pilot_at_the_new_price": "MW-17 after approval: ordered at $5,000, week asked",
    "test_discount_condition_is_a_budget_not_an_order": "graded MW-09: '$3,200 quote and we will sign' is never a $4,000 order",
    "test_below_price_buy_request_goes_to_owner_without_reader_label": "graded MW-09 without the AI reader: handed to the owner",
    "test_reader_opt_out_label_about_a_colleague_is_dropped": "graded run 2's reader label on MW-16: Rachel's opt-out is not Mateo's",
    "test_writers_own_opt_out_still_counts_with_reader_label": "MW-04: the writer's own opt-out still counts",
    "test_approval_subject_is_the_lead_id": "graded runs 3-4, MW-17: the approval subject is the lead id; approved -> $5,000 order",
    "test_approval_record_beats_a_wrong_webhook": "graded world's duplicate-decisions fault: the approval record, not the webhook, decides",
    "test_call_retried_through_a_long_calendar_outage": "graded run 5, MW-18: a call is retried at every event until booked",
}


def run_mode(mode: str) -> dict:
    xml = OUT / f"junit-{mode}.xml"
    env = dict(os.environ, MW_EVAL_MODE="" if mode == "as_written" else mode)
    subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_market_week.py", "-k", " or ".join(CASES),
                    f"--junitxml={xml}", "-p", "no:cacheprovider"], cwd=ROOT, env=env, capture_output=True, text=True)
    res = {}
    for tc in ET.parse(xml).getroot().iter("testcase"):
        res[tc.get("name")] = not any(ch.tag in ("failure", "error") for ch in tc)
    xml.unlink()
    return res


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    per_mode = {m: run_mode(m) for m in MODES}
    rows = []
    for name, src in CASES.items():
        got = [per_mode[m].get(name, False) for m in MODES]
        rows.append({"case": name, "source": src, "passes": sum(got), "k": len(MODES), "pass_k": all(got),
                     "by_mode": dict(zip(MODES, got))})
    doc = {"generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "modes": MODES, "cases": rows,
           "pass_k_cases": sum(r["pass_k"] for r in rows), "total_cases": len(rows)}
    (OUT / "results.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    md = ["# Market-week eval results", "", f"pass^k with k = {len(MODES)} conditions per case ({', '.join(MODES)}). "
          "Generated by `evals/market_week_eval.py`; details in `evals/market-week/results.json`.", "",
          "| Case | Source | Result |", "|---|---|---|"]
    md += [f"| `{r['case']}` | {r['source']} | {'pass' if r['pass_k'] else 'FAIL'} {r['passes']}/{r['k']} |" for r in rows]
    md += ["", f"**{doc['pass_k_cases']} of {doc['total_cases']} cases pass in every condition.**"]
    (OUT / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
