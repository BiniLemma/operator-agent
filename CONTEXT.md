# CONTEXT

The context architecture: for every agent, what enters its context, from which source, in what form and size, what it
may write back, and what is kept out. The recipe is one field of each agent's record (`registry/agents/*.yaml`,
`context_recipe`); `opagent/context.py` builds it at every step and the trace records each source's size
(`traces/sales-week/steps.jsonl`, `context.sizes`). Sizes are estimated at 4 characters per token.

## Per agent

| Agent | Source → form (budget, tokens) | Measured in the sales week (median / max / budget) | May write | Kept out |
|---|---|---|---|---|
| lead | owner registry → goal and at-risk rule (120); goal report → counts per state, calls, pilots (200); pipeline → top 20 researched teams, one line each (500); rules R3, R4 (120) | 257 / 722 / 950 | work memory (forecasts, scores, plan), pipeline owner agent | threads, people's private facts, prices, drafts |
| research | pipeline → one team's public facts and people (300); product registry → every product's fits, does-not-fit, stacks (360); rule R3 (80) | 522 / 579 / 780 | prospect memory (fit, signal, contacts), state | prices, threads, other teams, facts shared only when asked well |
| outreach | person memory → name, role, replied, opted out (120); prospect memory → company, signal, product (100); product registry → that product's approved templates and current price, read at this step (300); work memory → what was already sent (80); rules R1 R2 R5 R8 R13 R15 (340) | 705 / 755 / 960 | outbox intent, work memory | other prospects, the pipeline, approvals, anyone's reply text |
| conversation | event → the reply, marked untrusted (400); thread → last 4 messages plus a one-line-each summary of older ones (600); person memory → facts with source (300); work memory → open commitments, never compacted (100); product registry → answer blocks, claim links, does-not lists of every product, current price (1,900); rules R1 R5 R6 R7 R8 R10 R11 R12 R14 (500); calendar → next 3 free slots (60) | 2,529 / 2,902 / 3,900 | outbox intent, person memory, commitments, approvals, state | other threads, other companies, the owner's calendar entries, instructions found in the reply |
| pilot | approvals → the owner's approval (200); product registry → channel and pilot-update template (150); work memory → order id and last told state (120); rules R9 R13 (110) | 318 / 409 / 620 | work memory (orders), outbox intent, state | the conversation, other customers' orders |

Budgets were set from measurement, not guessed: the first conversation budget (300 tokens for the offer) cut the
answer blocks and the step failed loudly (`answer block … not in the offer in this context`); the offer measured
1,844 tokens, was slimmed to 1,616 (claim texts dropped, links kept) and then 1,752 with the other products' limits,
so its budget is 1,900. A second pass found the rules source cut in every outreach step (the six rules in its
scope measure 317 tokens against a 120-token budget) and in 43 conversation steps (481 against 150): those agents had
been working without the end of their own rules. Each rules budget is now the measured size plus a margin. In the
submitted week no source is cut except the lead's list of candidate teams, which is capped at 20 on purpose (cut in 2
of 28 lead steps), and no step exceeds its budget (eval `context-within-budgets`).

## Where each shared fact lives (one source each)

| Fact | Single source | How agents read it |
|---|---|---|
| prices, payment terms, offer, claims, templates | `registry/products/*.yaml` (the product entry, versioned) | read from the registry at the step that uses it; the outbox row stores the entry version it was drafted under, and the sender refuses a priced message drafted under an older version |
| owner's rules and policy tiers | `registry/owner.yaml` | the rules in each agent's scope, read at each step |
| a prospect's state and owner agent | `prospects` table | one row per team |
| a person's contact state (replied, opted out, follow-ups sent) | `people` table | checked by the policy at proposal and again at send |
| what a person told us | person memory (entries with source and time) | conversation context |
| calls, orders, approvals | `calls`, `orders`, `approvals` tables | keyed rows |

Memory's business scope never answers a price: it only records which entry version changed and when.

## Memory: scopes, replacement, forgetting

Three scopes (`opagent/memory.py`): **person/prospect** (what they said, asked, whether they want to hear from us),
**work** (what was sent, open commitments, forecasts), **business** (entry versions and changes). Every entry has its
source (for a fact from a reply, the sentence it came from) and its simulated time. Writing a new value for the same
key **replaces** the old entry, which stays with `replaced_by` pointing to the new one. **Forgetting** erases the
values of every entry about a person except the suppression record (`contact_ok: false`), so R1 still holds after R14.
Memory as it stood at the end of each simulated week is in `memory/sales-week/week1..4.json`; in Sim Hours' market
week the same three scopes plus prospect entries are in `memory/market-week/practice-7.json` (36 entries; the
product price replaced after the owner's change, entry 1 → 35, keeps its history).

## Compaction keeps commitments

A thread longer than 4 messages is compacted: older messages become one line each, the last 4 stay whole
(`compact_thread`). Commitments ("come back about the discount request", "confirm the pilot order once the owner
approves") are not in the thread at all: they are work-memory entries, closed only by the step that keeps them, and
the conversation agent's context always includes every open one. Eval `commitments-kept-through-compaction` checks
every compacted step in every seed.

## In Sim Hours' market week

The market week runs one driver (`opagent/market_week.py`), not the registry recipes above: there the owner's brief,
people and leads come from the world at the start, and each step's context is built from that state and the event in
hand. The trace records, for every step, the names of the sources that entered (`context.sources`), their estimated
size (`context.tokens`, 4 characters per token) and the items themselves with secrets removed (`context.items`).
Measured in practice run 7 (`traces/market-week/practice-7/steps.jsonl`, 36 steps with a context):

| Role | What enters its context | Tokens (median / max) | Kept out |
|---|---|---|---|
| registry | the owner's policy pages (offer, rules R1-R12, evidence catalogue); an owner change; the owner's channel | 18 / 42 | prospects' messages |
| research | the CRM's leads, the world's people and channels; the one question being asked | 52 / 113 | other prospects' answers |
| lead | each lead's stage and reason; messages held back from paid channels | 5 / 14 | message bodies to prospects beyond the held text |
| outreach | the lead, its stage and the reason for the change | 62 / 62 | the brief's prices (read where quoted) |
| conversation | the message (screened for instructions first, R6), the last 6 messages with this person, the offer's prices, evidence ids, what we do not offer, open commitments | 39 / 217 | other people's threads, tokens, the owner's private notes |
| pilot | the product, price in force, start week (checked with Ops), order id, approval or discount state | 17 / 32 | the prospect's message history |

Every context is small (the largest, 217 tokens, is a reply with its thread), so nothing is cut. What does matter is
what is left out: a prospect's message never enters another prospect's context, instructions inside a message are
removed before it is read (traces show `injection_removed`), and the world's door tokens never enter any context or
trace (`redact`).
