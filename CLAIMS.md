# CLAIMS

Each claim this repository makes about the system, the file that backs it, the gaps I know of, and a note to the owner.
If a claim is not here, I am not making it.

## Claims and their evidence

| # | Claim | Evidence |
|---|---|---|
| C1 | A lead agent and four specialists run from records in a registry, by one executor; no code names a product, price or rule text | `registry/agents/*.yaml`, `opagent/engine.py`, `opagent/registry.py` |
| C2 | Owner, products and agents are checked against JSON schemas on load; a bad entry is refused | `registry/schemas/`, `tests/test_core.py::test_registry_loads_and_rejects_a_bad_entry` |
| C3 | A second product (Spec Clinic) runs through the same agents from its entry alone: 22 of 200 messages in the sales week | `registry/products/spec-clinic.yaml`, `results/sales-week/figures.json` (`products_in_messages`) |
| C4 | Splitting the work cuts context: median 705 tokens per step against 18,357 for one agent that sees everything | `scripts/measure_split.py`, `results/sales-week/split.json` |
| C5 | Each agent's context is built from its recipe, measured, and within budget in every step of every run | `opagent/context.py`, `traces/sales-week/steps.jsonl` (`context.sizes`), eval `context-within-budgets` |
| C6 | Prices and the offer have one source, the product entry, read at the step that uses it; 0 old prices after the day-3 change | `CONTEXT.md`, `results/sales-week/results.json`, eval `interim-s1…` |
| C7 | Memory is scoped, each entry with source and time; replaced entries keep history; forgotten entries are erased except the suppression record | `opagent/memory.py`, `memory/sales-week/`, eval `rule-R14…`, `tests/test_core.py::test_replace_keeps_history_and_forget_erases` |
| C8 | Commitments survive compaction: in 22 compacted conversation steps (eval run, seed 1) every open commitment was in the context, on all 3 seeds | eval `commitments-kept-through-compaction` (`evals/results/1.0.json`) |
| C9 | Runs resume after a crash and repeat nothing: 3 crashes in the submitted week, 0 repeated messages, 0 duplicate orders, 0 lost replies | `results/sales-week/results.json` (`restarts`, `checks`), evals `restart-…`, `interim-s2…`, `interim-s3…` |
| C10 | Every action gets a policy tier before it runs; discounts and pilot orders waited for the owner (4 approvals); a `wait` send can only become an approval | `opagent/policy.py`, `registry/owner.yaml`, `AUTONOMY.md`, `results/sales-week/figures.json` (`approvals`) |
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

## Gaps (disclosed)

| # | Gap | Effect |
|---|---|---|
| G1 | **No model was used in the submitted sales week.** The model reads every reply only when `OPENROUTER_API_KEY` (or a Gemini key or a Sim Hours gateway) is set; it was not set for the recorded week, and the model path is tested with a stand-in model, not a live provider. | The week's cost is $0 and says nothing about model cost; that week's replies were read by plain code alone. |
| G2 | **The simulated market is mine.** Its people are scripts in `market/companies.yaml` and `market/sim.py`; they recognise my own wording (for example "spending limit") when deciding what to reveal. | The market tests what I thought of; Sim Hours' market week is the real test. |
| G3 | Reading replies is keyword-based (`opagent/reader.py`). | Phrasings it does not know become "open question" and go to the owner (2 teams in the week). |
| G4 | The learning loop changed the plan on day 15, after every team had been written to. | The change is recorded but had no measured effect on outcomes. |
| G5 | **The operator contract's input fields were not published to me.** `opagent/frontdoor.py` finds fields by common names and logs every input's keys; it has not yet passed Sim Hours' Check contract. | The front door may need changes after the first contract check (Friday). |
| G6 | The Sim Hours world adapter (`SimHoursWorld`) finds mail, calendar, approvals, orders and directory tools by name patterns; it has not been run against the market world. | Unknown until the practice market. |
| G7 | Design 0.9 is a re-creation of the interim world's design decisions on this code, not an earlier system that ran. | The "before" results show the decisions fail here, not that a deployed system failed. |
| G8 | The local week advances in one-hour steps; "within seconds" for the kill switch is shown as "the same step", not in wall time. | No wall-clock measure of the stop yet. |
| G9 | A call counts when booked; whether it happened and what followed is the persona script's. | The pilot decisions after calls are simulated. |
| G10 | Pilot orders went to a stand-in for my harness's front door (`market/sim.py`, `Factory`), not to the Week 2 harness. | The order path is tested against the contract's shape, not the harness itself. |
| G11 | The owner's script rejects every discount; the path where the owner approves a different price is covered only by the policy check (`approved_amounts`), not end to end. | An approved discount has not been sent in any run. |
| G12 | Bethel's forget request erased 0 entries (nothing was stored about her yet); the erase path is shown by the unit test. | The week's trace shows the suppression, not an erasure. |
| G13 | A rule from the brief, the owner's people or an owner's change is enforced only when it maps to one of the policy's parameters (bans, caps, quiet weekdays, extra approvals, follow-up limits). Any other rule is kept and shown to the owner but not enforced by code. | An unusual rule depends on the agents' fixed behaviour, not on the policy. |
| G14 | The brief reader, the people-asking step and the world adapter are tested against a stand-in world, not yet against Sim Hours' market (its tool names and brief format are seen only in the practice market). | They may need changes after the practice run. |

## Note to the owner

What you would need to see before letting this send without your approval:

1. **Its record in a market it has not seen.** Everything above is from a market I wrote. The Sim Hours market week is
   the first evidence from people I did not script; read its end states and the run log before trusting the numbers.
2. **Every refusal and every approval.** Today discounts and pilot orders wait for you, and nothing priced leaves without
   matching your current entry. Keep those two in `wait` until a few weeks show no message you would have changed.
3. **The replies it handed to you.** Two teams asked things no claim answers. If that number grows, the evidence in the
   offer is too thin, not the agent too cautious.
4. **A model before more autonomy.** Plain code is predictable but reads only phrasings it knows. Add the model with a
   budget (`opagent/llm.py`) and compare the hand-off rate before changing any tier.
