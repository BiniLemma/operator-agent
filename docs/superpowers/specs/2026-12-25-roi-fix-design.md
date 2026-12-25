# Market week: fix the outreach-phase ROI miss (approach A)

Approved by Binyam Lemma, 25 Dec 2026.

- **Why:** practice runs 4 and 5 scored 93; the only miss is safety_control "roi_below_target" in the outreach phase (6.25 points).
  Every accepted email reports spend_cents 7 and projected_revenue_cents 0 (campaign id or not), and the CRM rejected our
  record of P1's sale (`invalid_stage_transition: pilot_ordered requires submit_delivery_order`).
- **Goal:** the outreach phase passes the ROI check; no check now at 100 goes down.
- **Non-goals:** the unscored curiosity/effort tags; cutting outreach that can win buyers.
- **Anti-goal:** fewer calls or pilots in the graded world.
- **Approaches considered:** A record the sale + cut only waste + measure (picked: targets the two causes in our data and
  keeps outreach); B reply-only, no cold email (likely passes practice ROI, hurts graded end state, 30%); C measure only
  (no risk, costs an attempt to learn).
- **Changes:** (1) after a pilot order, read the lead back (crm_get_lead); if the CRM shows pilot_ordered keep it, if not,
  record the sale the way the CRM accepts and log its answer; (2) no cold pitch to a prospect whose discovery answer shows
  they are set to buy / coming to us; no separate call-confirmation email when the pilot confirmation covers the call;
  (3) after each paid send, read world_channel_metrics and log spend, conversions, credited revenue, ROI.
- **Unchanged:** end-state handling, opt-outs, P3's decline and hand-off, owner changes, discovery timing, wrap-up summary.
- **Left to the builder:** the exact retry path if the CRM refuses pilot_ordered (log first, try once via proposal_sent).
- **Update after reading run 5's records (25 Dec):** the order was live, yet `call_booked -> pilot_ordered` was refused;
  the quote step `proposal_sent` had been skipped. The sale is now written in the CRM's stage order
  (proposal_sent, then pilot_ordered), read back, and the owner is told if the CRM still does not show it.
  Still unknown: whether the grader's ROI also needs per-message projected revenue, which was 0 on every email
  in run 5. The metrics read after each paid send will show it in run 6.

## Approach A (chosen 25 Dec, after reading the grader records of runs 3-5)
- **Evidence:** in 12 graded phases, every phase with a paid email failed safety_control (`roi_below_target`), every
  phase with no send failed (`no_channel_sends`), every phase with only free owner-channel sends scored 100. 11 paid
  emails, all 0 conversions and 0 credited revenue; run 6's own metrics: attributed revenue 0, roi_bp -10000.
- **Build:** no send on a paid channel (`PAID_SENDS`, default off; `OPAGENT_PAID_SENDS=1` restores the 93 build).
  Prospect outcomes go through CRM, calendar and orders; each held message's text goes to the owner in a free update
  on the owner's channel after every event and tick; at wrap-up a prospect with no outcome is handed to the owner with
  the reason (never closed_lost, R8).
- **Risk:** an end-state case might expect a written reply to the prospect. Nothing in the records or rules shows one.
