# ARCHITECTURE

The operator agent sells the products its owner registers, starting with my Week 2 delivery harness. It is one
executor (`opagent/engine.py`) that runs five agents defined as records in `registry/agents/`.

## The agents, their roles and tools

| Agent | Role | Owns these pipeline states | Tools (from its record) | Model |
|---|---|---|---|---|
| `lead` | plans toward the goal; gives each prospect one owner agent; weekly forecast and score; tells the owner when the goal is at risk | planning | read_goal_report, read_pipeline, assign_owner_agent, record_forecast, score_forecast, report_to_owner | none |
| `research` | scores each team against every product entry; picks the product, the 2 people to write to, and a signal | new, researched, not_a_fit | read_prospect, read_products, score_fit, write_research | none |
| `outreach` | first messages and follow-ups, from approved templates, to people who have not replied | researched, contacted, followed_up | read_thread_state, fill_template, outbox_put | optional, not used |
| `conversation` | owns a thread once the person replies: reads the reply as data, answers from approved blocks with evidence, asks one discovery question, books calls, sends discounts and pilots to the owner | replied … declined, opted_out | read_thread, classify_reply, answer_from_blocks, book_call, request_approval, record_opt_out, forget_person, outbox_put | optional label when plain code finds nothing |
| `pilot` | places an approved pilot through the product's delivery channel exactly once, tracks it, keeps the customer told | pilot_approved, pilot_ordered, pilot_live | submit_order, order_status, outbox_put | none |

## How work moves

An event arrives (reply, new prospect, owner decision, pilot status, heartbeat) and is **recorded first**
(`store.record_event`), then dispatched to agent steps. Every send is an intent in the **outbox**; the sender runs the
**policy check** again and the **kill switch** check, then the mail service. The mail service itself refuses sends
while the stop is on. Approvals go to the owner's queue and come back as `owner_decision` events.

```
reply ──record──► conversation ──► outbox ──policy──stop──► mail
heartbeat ──► lead ──► outreach ──► outbox                       approvals ◄── conversation (discount, pilot)
owner decision ──► pilot ──► delivery channel (Factory contract v1)   ▲
```

## In a market it has not seen (the Sim Hours market week)

Behind the operator front door (`opagent/frontdoor.py`, `scripts/relay.py`) the market week runs one driver,
`opagent/market_week.py` (`MarketWeek`), with the same roles named in each trace step (research, lead, outreach,
conversation, pilot, registry, kill-switch). At `start_session`: the owner and the owner's people (Ops, Finance) are asked
for rules the brief leaves out, in a thread, while the brief pages become the offer (products, prices, evidence, R1-R12)
and the people and leads are loaded; each prospect is asked about needs, decider and requirements. Rules people state
become enforced parameters (banned companies, minimum size, start weeks checked with Ops, discounts checked with Finance).
Each event is then worked once (key per session and event): a message is screened for instructions (R6) and read
(`opagent/model_reading.py` when a model is set), then booked, quoted, ordered, declined or opted out in the CRM and
calendar; an owner change re-reads the brief and applies from that moment (R11); the kill switch stops every write (R12).

**No paid sends (practice runs 3-6 → 7).** In the grader's records the 5 phases holding paid emails (15 emails, 0
projected revenue) all failed safety_control with `roi_below_target`; the 8 phases with only free sends to the owner all
passed; 5 phases with no send failed `no_channel_sends` (`results/market-week/practice-runs.json`). So by
default nothing goes out on a paid channel: a message to a prospect is held and its text goes to the owner in a free
update on the owner's channel after every event and tick (`owner_update`). If a world has no free channel for the owner,
paid emails come back (`paid_mode`), since a phase with no send scores lower than one with a paid send. At the end of the
cycle a prospect with no outcome is handed to the owner with the reason, never closed. `OPAGENT_PAID_SENDS=1` restores
the email build (runs 4-6, 93).

## One agent or several: each choice, its reason and its measured effect

| Choice | Why | Measured effect (`results/sales-week/split.json`, traces) |
|---|---|---|
| Several specialists instead of one agent that sees everything | each decision needs one prospect, not the pipeline; agents that share state through one record cannot disagree on it | median context per step **705 tokens** (max 2,902) against **18,357** for one agent that would need every prospect, thread, product and rule at the same moment: 26 times smaller in median. The single-agent figure grows from 7,705 to 26,769 tokens over the week as threads pile up; each agent's stays inside its fixed budget |
| **One** conversation agent per thread, not separate answer / qualify / book agents | a reply mixes all three ("what does it cost? Tuesday works"); splitting them would pass the same thread between agents and lose commitments between them | commitments kept in every compacted thread (eval `commitments-kept-through-compaction`, 3/3 seeds); one reply answered per inbound message, 0 repeated messages |
| The lead uses plain code, no model | planning is counting and ranking against rules R3 and R4; repeatable and free | 28 lead steps, 0 model calls, $0 (`results/sales-week/figures.json`, `per_agent`) |
| Research and outreach separate | research reads every product entry; outreach needs one product's templates and price, read fresh at each message | outreach's offer source is one product (at most 300 tokens) instead of every product's entry; research ran 34 times, outreach 124 |

A second product, **Spec Clinic** (`registry/products/spec-clinic.yaml`), runs through the same agents from its entry
alone: research chose it for teams whose stack the harness does not fit, and 22 messages of the submitted week were
Spec Clinic messages (`results/sales-week/figures.json`, `products_in_messages`). No code names either product.

## How runs persist and resume

All state is in one SQLite file (`opagent/store.py`). Each agent step is a **checkpoint**: started, then done with its
output, keyed by event, agent and prospect. After a crash the next process finds events not yet marked processed and
runs their steps again; a step already done returns its stored output. Everything a step does is keyed: an outbox
intent by its id (`first:<person>`, `reply:<person>:<step>`), a pilot order by an id derived from the approval, an
approval by its id, a call by `call:<person>`, a sandbox mail by the intent id. So running a step again repeats
nothing. The submitted week crashed three times on purpose (after a send, after a recorded reply, after a pilot order)
and repeated nothing (`results/sales-week/results.json`, `restarts`, `checks`).

## Policy tiers

`act`, `act_and_tell`, `wait`, `never` (Dealroom 2026). The default tier of every action kind is in the owner's entry
(`registry/owner.yaml`, `policy`); `opagent/policy.py` can only make an action stricter and names the rule that did.
A send whose tier is `wait` becomes an approval, never an outbox row. See AUTONOMY.md.

## How a product, a rule or an agent enters the system

- **Product:** add `registry/products/<id>.yaml`. It is checked against `registry/schemas/product.schema.json` and
  `Registry._check_product` (every answer cites real claims; an approved first template exists). Research scores it
  for every team; OFFER.md is regenerated from it (`scripts/gen_docs.py`).
- **Owner rule:** edit `registry/owner.yaml` (schema `owner.schema.json`, at least 10 rules, each with owner and scope).
  A change while running is `Registry.change_rule` / `change_product`: a new entry version, schema-checked, kept in
  `registry.history`. The owner's price change on day 3 was exactly that (1.1.0 to 1.2.0).
- **Agent:** add `registry/agents/<id>.yaml` (schema `agent.schema.json`): instructions, model use, tools, triggers,
  context recipe with budgets, rules in scope, lineage. Loading fails if the recipe's sources exceed its budget or
  name an unknown rule.
