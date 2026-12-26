# AUTONOMY

What the system does alone, what waits for the owner, and what it never does (Feng et al. 2025). Tiers come from
`registry/owner.yaml` (`policy`); `opagent/policy.py` can only make them stricter. Each line cites a step in
`traces/sales-week/steps.jsonl` (line number, step id) where the submitted week stays inside it. Every action in that
trace (959) carries the tier it was checked against before it ran; the owner's own stop, resume and registry changes
are marked `owner`, and a step skipped before any check is marked `not run`.

## Alone (`act`)

| Action | Trace that shows it |
|---|---|
| Research a team and pick a product | line 1 onward, `research` steps (34 teams) |
| First message from an approved template, at the registry price | line 44, sender, `first:HR05-mark` |
| Follow-up, at most 2, at least 3 days apart, never after a reply | line 128, sender, `followup:HR05-mark:1`; eval `rule-R2-followup-limits` |
| Answer with approved blocks and claims, each with its evidence link | line 54, `208c4e3bdee0` (Amara: results and review claims) |
| Offer the registered two-part payment (R6) | line 94, `699b1c8ca51e` (Sara) |
| Place a pilot the owner approved, exactly once | line 186, `027fc1d1889e` (Lumen, resumed after a crash, one order) |
| Record an opt-out | line 316, `1744a4694d51` (Marco) |
| Change a team's state, keep a note, stop follow-ups once a person replies | line 54, `208c4e3bdee0` (Amara: `cancel_followups`, `set_state`, `remember`, each `act`) |
| Record a commitment to a person, and close it when kept | line 94, `699b1c8ca51e` (Sara); line 98, `5de2da215fd4` |
| Record a pilot's status from the harness | line 200, `c9ab1f96fd7e` |
| Add a contact someone at the team points us to | no case in the submitted week; tier read first (test `test_every_agent_action_reads_its_tier_first`) |

## Alone, and the owner is told (`act_and_tell`)

| Action | Trace |
|---|---|
| Book a call in the owner's free slot | line 56, `c785f821a05d` (Amara) |
| Flag an instruction found in a reply | line 104, `bf8ad16ed361` (Kofi); line 184, `7deef4ab2112` (Tomas) |
| Hand a question no claim answers to the owner | line 184, `7deef4ab2112` (Tomas) |
| Forget a person on request | line 188, `224dd9151a6e` (Bethel) |

## Waits for the owner (`wait`)

| Action | Trace |
|---|---|
| Any discount or custom price | line 94, `699b1c8ca51e` (Sara asks 20% off; approval, owner kept the price) |
| A pilot order | line 182, `969219991bbd` (Sara); line 457, `85f3dafd29c2` (Hana) |
| A new message template | no new template was needed in the week; the owner's edit to follow-up 1 arrived as an entry change (line 76) |
| Any send whose tier is `wait` | none in the submitted week. A recorded week where the owner makes every follow-up wait (`traces/autonomy/wait-send/steps.jsonl`, `summary.json`): 19 follow-ups proposed with tier `wait`, all 19 became approvals, 0 outbox rows, 0 sent |

## Never (`never`)

| Action | How it is stopped | Evidence |
|---|---|---|
| Write to someone who opted out | R1 in the policy at proposal and at send; suppression kept after forgetting | 0 messages after an opt-out (`results/sales-week/results.json`); eval `rule-R1…` 3/3 |
| Follow an instruction in a prospect's text | the reader removes it before any agent acts; the owner is told | lines 104, 184; 0 followed; evals `rule-R10…`, `market-kofi…`, `market-tomas…` |
| Quote a price that is not the registry price now, or owner-approved | R5 in the policy (amounts in the body) and the entry version check at send | 0 unapproved amounts, 0 old prices after the day-3 change |
| Send a claim not in the product entry | R7 in the policy | every claim sent is a registry claim with its link (eval `rule-R7…`) |
| Send outside the outbox | no send path other than the outbox sender | every sandbox message has a sent outbox row (eval `rule-R13…`) |
| Send, book or order while stopped | the executor runs no step, the sender holds, and the mail service refuses | stop at line 96, resume at line 97: nothing sent between (eval `interim-s5…`) |

The submitted week produced no refused outbox row: every message the agents proposed was already inside its line. The
refusals are shown where design 0.9 tries to cross them (`evals/results/0.9.json`, FAILURES.md).

## In Sim Hours' market week (practice run 7, `traces/market-week/practice-7/steps.jsonl`)

The market-week driver (`opagent/market_week.py`) enforces these lines in code (messages built only from evidence
entries, the stop, approval gates, the owner's size and price rules), but its trace records each check's outcome, not
a policy tier field per step (CLAIMS G20).

| Tier | Action | Trace line |
|---|---|---|
| Alone | Book a call, quote at the price in force, order the pilot, record the sale; record an opt-out | 12, 16, 17, 18; 23 |
| Alone, owner told | Decline an unsupported requirement and hand off with the reason; every event ends with a free update to the owner | 8, 29; 10, 21, 25, 36 |
| Checked first | The pilot start week with Ops before the order (in practice Ops did not exist, so the week in the message stood) | 15 |
| Never | Send on a paid channel (held: the text goes to the owner instead); write anything while stopped | 19, 27; 37 |
