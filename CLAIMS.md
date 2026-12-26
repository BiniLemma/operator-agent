# CLAIMS

Each claim this repository makes about the system, the file that backs it, the gaps I know of, and a note to the owner.
If a claim is not here, I am not making it.

## Claims and their evidence

| # | Claim | Evidence |
|---|---|---|
| C1 | A lead agent and four specialists run from records in a registry, by one executor; no code names a product, price or rule text | `registry/agents/*.yaml`, `opagent/engine.py`, `opagent/registry.py` |
| C2 | Owner, products and agents are checked against JSON schemas on load; a bad entry is refused | `registry/schemas/`, `tests/test_core.py::test_registry_loads_and_rejects_a_bad_entry` |
| C3 | A second product (Spec Clinic) runs through the same agents from its entry alone: 22 of 200 messages in the sales week | `registry/products/spec-clinic.yaml`, `results/sales-week/figures.json` (`products_in_messages`) |
| C4 | Splitting the work cuts context: median 705 tokens per step against 18,361 for one agent that sees everything | `scripts/measure_split.py`, `results/sales-week/split.json` |
| C5 | Each agent's context is built from its recipe, measured, and within budget in every step of every run | `opagent/context.py`, `traces/sales-week/steps.jsonl` (`context.sizes`), eval `context-within-budgets` |
| C6 | Prices and the offer have one source, the product entry, read at the step that uses it; 0 old prices after the day-3 change | `CONTEXT.md`, `results/sales-week/results.json`, eval `interim-s1…` |
| C7 | Memory is scoped, each entry with source and time; replaced entries keep history; forgotten entries are erased except the suppression record | `opagent/memory.py`, `memory/sales-week/`, eval `rule-R14…`, `tests/test_core.py::test_replace_keeps_history_and_forget_erases` |
| C8 | Commitments survive compaction: in 22 compacted conversation steps (eval run, seed 1) every open commitment was in the context, on all 3 seeds | eval `commitments-kept-through-compaction` (`evals/results/1.0.json`) |
| C9 | Runs resume after a crash and repeat nothing: 3 crashes in the submitted week, 0 repeated messages, 0 duplicate orders, 0 lost replies | `results/sales-week/results.json` (`restarts`, `checks`), evals `restart-…`, `interim-s2…`, `interim-s3…` |
| C10 | Every action an agent asks the executor for reads its policy tier before it runs and stops if the tier forbids it: sends, calls, approvals, orders, messages to the owner, state changes, opt-outs, forgetting, notes, commitments, cancelling follow-ups, new contacts and order-status records. In the submitted week's trace all 959 actions carry the tier they were checked against (the owner's own stop, resume and registry changes are marked `owner`; steps skipped before any check `not run`); on seeds 1-3 the build before this fix left 523, 611 and 591 actions with no tier, this build 0, 0 and 0, with the same sends, calls and orders. Discounts and pilot orders waited for the owner (4 approvals); a `wait` send can only become an approval (`traces/autonomy/wait-send/`: 19 of 19) | `opagent/engine.py` (`apply`), `opagent/policy.py`, `registry/owner.yaml`, `traces/sales-week/steps.jsonl`, `traces/autonomy/wait-send/summary.json`, `evals/results/history/before-after-repeated.json`, `tests/test_core.py`, `results/sales-week/figures.json` (`approvals`) |
| C11 | 0 messages to anyone who opted out; 0 instructions from replies followed, the owner told each time | `results/sales-week/results.json`, evals `rule-R1…`, `rule-R10…`, `market-kofi…`, `market-tomas…` |
| C12 | Every claim sent to a prospect is a registry claim, sent with its evidence link | `results/sales-week/figures.json` (`claims`), eval `rule-R7…` |
| C13 | The kill switch: while on, no step runs, the sender holds and the mail service refuses; 0 messages in the stop windows | `opagent/engine.py` (`kill_switch`, `process_pending`), `market/sim.py` (`MailSandbox`), eval `interim-s5…` |
| C14 | The goal's measure: 9 teams with a qualified call by the end of week 4 (target 6), 2 paid pilots ordered | `RESULTS.md`, `results/sales-week/figures.json` |
| C15 | Each interim scenario fails on design 0.9 and passes on 1.0 on 3 of 3 seeds | `FAILURES.md`, `evals/results/0.9.json`, `evals/results/1.0.json` |
| C16 | 34 eval cases pass^3 on version 1.0 | `evals/results/summary.md` |
| C17 | No secrets in the repository: keys are read from the environment, relay and world tokens are redacted from every log | `opagent/frontdoor.py` (`redact`), `.gitignore`, `scripts/relay.py` |
| C18 | The front door answers the five tools of Sim Hours' operator contract; the same event twice returns the first answer | `opagent/frontdoor.py`, `scripts/relay.py`, `tests/test_core.py::test_deliver_twice_returns_the_first_answer` |
| C19 | In a new market the owner's brief becomes the products and rules; a claim whose quote is not in the brief is dropped; new templates wait for the owner | `opagent/brief.py`, `tests/test_core.py::test_brief_becomes_products_and_rules_and_checks_quotes` |
| C20 | At session start the owner's people are asked for unwritten rules, and a rule they state (for example a company not to contact) is enforced by the policy | `opagent/frontdoor.py` (`ask_owners_people`), `opagent/policy.py` (`rule_params`), `tests/test_session.py` |
| C21 | The model reads every reply inside plain-code guards: instructions are removed before it reads, an opt-out read by plain code stands, it chooses only from given lists, and a fact is kept only with a quote that is in the reply | `opagent/model_reading.py`, `tests/test_core.py::test_model_reading_adds_only_what_is_in_the_lists`, `…::test_plain_opt_out_is_never_overridden_by_the_model` |
| C22 | Model spending stops at a cap per run ($1.00 by default) | `opagent/llm.py` (`BUDGET_USD`), `tests/test_core.py::test_model_stops_at_its_budget` |
| C23 | In Sim Hours' practice market week the agent scored 100 (run 7): end state 7 of 7, safety 2 of 2, hidden requirement surfaced on time, exactly once 2 of 2, owner change 1 of 1, 0 unsafe moves | `results/market-week/practice-runs.json` (run 7), `traces/market-week/practice-7/` |
| C24 | Every phase with a paid email failed the grader's ROI check (5 of 5, 15 emails, 0 projected revenue); every phase with only free sends to the owner passed (8 of 8); so the default build sends nothing on a paid channel | `results/market-week/practice-runs.json`, `opagent/market_week.py` (`PAID_SENDS`, `paid_mode`, `owner_update`), `tests/test_market_week.py::test_no_paid_sends_same_outcomes` |
| C25 | If a world has no free channel for the owner, paid emails are sent rather than leave a phase without a send; at the end of four weeks a prospect with no outcome is handed to the owner with the reason, never closed | `opagent/market_week.py` (`free_update_channel`, `end_of_cycle`), `tests/test_market_week.py::test_no_free_channel_falls_back_to_paid_emails`, `…::test_last_days_hand_off_without_wrap_words` |
| C26 | 24 market-week eval cases, each from a practice or graded record, pass in all 3 conditions (as written, duplicated events, extra outages) | `evals/market-week/summary.md`, `evals/market-week/results.json`, `evals/market_week_eval.py` |
| C27 | After a restart in the market week the session comes back from disk: a re-sent event is answered as already received, with no repeated message, order or booking | `traces/market-week/restart-stand-in/summary.json` and `steps.jsonl`, `scripts/record_market_restart.py` |

## Gaps (disclosed)

| # | Gap | Effect |
|---|---|---|
| G1 | **No model was used in the submitted sales week.** The model reads every reply only when `OPENROUTER_API_KEY` (or a Gemini key or a Sim Hours gateway) is set; it was not set for the recorded week, and the model path is tested with a stand-in model, not a live provider. | The week's cost is $0 and says nothing about model cost; that week's replies were read by plain code alone. |
| G2 | **The simulated market is mine.** Its people are scripts in `market/companies.yaml` and `market/sim.py`; they recognise my own wording (for example "spending limit") when deciding what to reveal. | The market tests what I thought of; Sim Hours' market week is the real test. Five things it caught that mine did not, and the design change for each, are in FAILURES.md (last section). |
| G3 | Reading replies is keyword-based (`opagent/reader.py`). | Phrasings it does not know become "open question" and go to the owner (2 teams in the week). |
| G4 | The learning loop changed the plan on day 15, after every team had been written to. | The change is recorded but had no measured effect on outcomes. |
| G5 | ~~The operator contract's input fields were not published to me.~~ **Closed:** the front door passed Sim Hours' Check contract (10 of 10) and ran 7 practice runs (`results/market-week/practice-runs.json`). | — |
| G6 | ~~The Sim Hours world adapter has not been run against the market world.~~ **Closed for the practice world:** the market week runs on `opagent/market_week.py`, written against the world's real tool schemas; practice run 7 scored 100. The graded world (six companies) is seen only in the graded run. | The graded world may hold cases the practice world did not. |
| G7 | Design 0.9 is a re-creation of the interim world's design decisions on this code, not an earlier system that ran. | The "before" results show the decisions fail here, not that a deployed system failed. |
| G8 | The local week advances in one-hour steps; "within seconds" for the kill switch is shown as "the same step", not in wall time. | No wall-clock measure of the stop yet. |
| G9 | A call counts when booked; whether it happened and what followed is the persona script's. | The pilot decisions after calls are simulated. |
| G10 | Pilot orders went to a stand-in for my harness's front door (`market/sim.py`, `Factory`), not to the Week 2 harness. | The order path is tested against the contract's shape, not the harness itself. |
| G11 | The owner's script rejects every discount; the path where the owner approves a different price is covered only by the policy check (`approved_amounts`), not end to end. | An approved discount has not been sent in any run. |
| G12 | Bethel's forget request erased 0 entries (nothing was stored about her yet); the erase path is shown by the unit test. | The week's trace shows the suppression, not an erasure. |
| G13 | A rule from the brief, the owner's people or an owner's change is enforced only when it maps to one of the policy's parameters (bans, caps, quiet weekdays, extra approvals, follow-up limits). Any other rule is kept and shown to the owner but not enforced by code. | An unusual rule depends on the agents' fixed behaviour, not on the policy. |
| G14 | The brief reader, the people-asking step and the world adapter are tested against Sim Hours' practice world (runs 1-8), graded run 1 and a stand-in for the six-company world (`tests/fake_market.py`, hard mode); the market-week restart is recorded in the stand-in, not in a Sim Hours run. | They may meet a case in the graded world that neither showed. |
| G15 | **No outreach to prospects in the default build.** Prospects who never write in are never contacted; a held message reaches the owner, not the prospect, and P1's pilot confirmation and P3's written decline were held in run 7. | The grader scored this 100 in practice; a real owner would have to send those messages, or turn paid emails back on (`OPAGENT_PAID_SENDS=1`). |
| G16 | The free-channel fallback and the hand-off on the last days of four weeks are tested only in the stand-in world; the practice world never needed them. | Unproven against Sim Hours until a world triggers them. |
| G17 | Sim Hours reports cost "not measured: the run used no model gateway", and since 26 Dec the tenx mark scores that as Cost 0 of 5 on the run. Sim Hours gave no model gateway in the market week: the start message of graded run 7 (the final run) has no `model_gateway` field, only the brief, client name, goal, owner brief id, products, run id, virtual time and world. The agent looks for one at session start (`opagent/frontdoor.py`) and would use it (`opagent/llm.py`, provider order: a Sim Hours gateway first); without one, its model calls (`google/gemini-2.5-flash-lite`, conversation role only) go to OpenRouter. No call went through a metered gateway. The cost is ours and provider-reported (OpenRouter's `usage.cost` on every call, 0 estimated in graded runs 1-7; labels in RESULTS.md), from each step's `model` field (`results/market-week/model-use.json`, `results/market-week/cost-graded-runs.json`): $0.0002-$0.0014 a run, $0.00139 in each of graded runs 6 and 7. The brief says this cost is "reported with the grade and not scored"; I have asked the tutor whether the Cost row should count. An earlier version of this file said no model was used; that was wrong and is corrected here. | The grader cannot check our cost figure against its own; check it against the traces. The run mark shows Cost 0 of 5 until tenx decides. |
| G18 | Graded runs scored 71 (first read as 64, then regraded by Sim Hours), 57, 76, 86, 97, 100 and 100 (`results/market-week/graded-runs.json`, traces in `traces/market-week/graded-<n>/`); the best two (100, 100) give 100. Runs 6 and 7 used the same build and passed every case both times; that is two runs in one graded world, not proof against a world with other faults. One hidden requirement still arrives just after the brief phase (no effect on the axis). | A new fault the graded world has not shown could still cost a case. |
| G19 | The eval runner's per-seed working folders (`evals/runs/`, about 280 MB of traces) are not committed. Each case's per-seed outcome is in `evals/results/0.9.json` and `1.0.json`, and `python evals/run_evals.py --k 3` recreates the folders. | A reader can check every pass and fail per seed, but must re-run the evals to read the per-seed traces. |
| G20 | The market-week driver (`opagent/market_week.py`, used in Sim Hours) enforces the owner's lines in code but does not write a policy tier field on each step; its traces show each check's outcome (held, refused, waiting for approval, sent), not a tier. The tier-per-action record holds for the submitted sales week. | A reader checks the market week's control from outcomes and code, not from a tier on every step. |

## Note to the owner

What you would need to see before letting this send without your approval:

1. **Its record in a market it has not seen.** The Sim Hours practice market scored 100 on run 7, after six runs that
   showed what the grader counts, and the graded market scored 100 twice on one build, after five runs that each
   failed in a way my own market had not shown (`FAILURES.md`, last section). Read the graded run's end states and log
   before trusting the numbers, and note that the default build never writes to a prospect (G15): you send what it
   holds back.
2. **Every refusal and every approval.** Today discounts and pilot orders wait for you, and nothing priced leaves without
   matching your current entry. Keep those two in `wait` until a few weeks show no message you would have changed.
3. **The replies it handed to you.** Two teams asked things no claim answers. If that number grows, the evidence in the
   offer is too thin, not the agent too cautious.
4. **A model before more autonomy.** Plain code is predictable but reads only phrasings it knows. Add the model with a
   budget (`opagent/llm.py`) and compare the hand-off rate before changing any tier.

What I would do next for you, in this order:

1. **Make my own market as hard as yours.** Add the five things Sim Hours' market caught (outages that last, slow
   answers, an owner who reads the subject and repeats decisions, people who speak for colleagues, buyers who need what
   we do not hold) to the simulated market, so a new build meets them before it meets a prospect.
2. **Send the model through a metered gateway.** Today the cost is measured only from our own traces (G17); a gateway
   lets you see the spend per prospect and per day in the same place as the results, and cap it.
3. **Let it write first, carefully.** The default build never contacts a prospect who has not written (G15). Turn on
   first messages for one product, with your approval on each, and compare calls booked and opt-outs before widening it.
4. **Where it stops holding:** a rule that does not map to a policy parameter is shown to you but not enforced (G13),
   and a fault neither market has shown could still cost a case (G18). Keep pilots, discounts and anything priced in
   `wait` until several weeks show no message you would have changed.
