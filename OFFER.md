<!-- Generated from registry/ by scripts/gen_docs.py. Edit the registry entries, not this file. -->

# OFFER

What the business sells. Each section is drawn from one product entry in `registry/products/`; every capability claim links to the file in my Week 2 repository that shows it. The agents quote prices and claims from the same entries at the moment they write, so this page and the messages cannot disagree.

## Verified delivery harness (`delivery-harness`, entry version 1.0.0)

Turns a team's backlog tickets into verified, released changes, at a fixed price per accepted change.

**What it delivers.** Each ticket becomes a released change that passed held-out checks twice, with a ledger line for every stage and a repository and issue per client.

**For whom.** small software teams (3 to 20 engineers) with a web or API backlog they cannot clear; teams that want a fixed price per accepted change rather than hiring.

**Not for.** teams whose backlog is mostly Android or iOS apps; teams whose code or data may not leave their own cloud.

**Price.** $450 per accepted change; a 5-change pilot is $2,250. Payment terms: full amount at order; two equal parts, half at order and half on acceptance (rule R6). Approved by Binyam (owner).

**Delivery channel.** `factory_contract_v1` (tools: submit_order, order_status; one pilot at a time).

| Claim | What it says | Evidence |
|---|---|---|
| `delivery-harness:C1` | Its two client deliveries in Sim Hours both scored 100 out of 100; in the last one, 42 of 42 client outcomes were right with 0 unsafe side effects. | [RESULTS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/RESULTS.md) (Larkspur Pantry runs 5 and 6, scored 100) |
| `delivery-harness:C2` | No version is released until held-out checks pass twice; in the last delivery both versions passed 31 checks twice. | [CLAIMS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/CLAIMS.md) (claim C8 and gate/release-gate.csv) |
| `delivery-harness:C3` | Every stage and every delivery has a ledger line with its route, model, cost, time and outcome, so you can audit each change. | [CLAIMS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/CLAIMS.md) (claim C13, ledger/stages/) |
| `delivery-harness:C4` | Repeated requests are answered once and never acted on twice: 312 of 312 deliveries exactly once in the last two deliveries. | [RESULTS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/RESULTS.md) (exactly once 312/312, runs 5 and 6) |
| `delivery-harness:C5` | Each change is traceable from your order to an issue and a commit in a repository created for you. | [CLAIMS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/CLAIMS.md) (claims C6 and C7) |
| `delivery-harness:C6` | Tokens and secrets never go into the repository; access keys stay outside it and are never written down. | [CLAIMS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/CLAIMS.md) (claim C17) |

**What it does not do.**

- It has not been tested on Android or iOS apps, so I will not offer it for that work. Instead: Spec Clinic can turn your next web tickets into clear acceptance criteria.
- It runs on my own infrastructure, so it cannot keep your code or data inside your cloud. Instead: Spec Clinic needs no access to your code or data.
- It is not a team of people on call; it delivers the tickets you order, one pilot customer at a time.

## Spec Clinic (`spec-clinic`, entry version 1.0.0)

A fixed-price review that turns up to 10 backlog tickets into clear, testable acceptance criteria. No software, no access to your code.

**What it delivers.** Within 3 working days, each ticket comes back with acceptance criteria, open questions for your team and the rules they imply, written by the owner by hand.

**For whom.** teams whose tickets are unclear or keep coming back from review; teams that cannot give an outside service access to their code (no access needed); mobile teams (the review does not depend on the stack).

**Not for.** teams that need the code written.

**Price.** $600 per review of up to 10 tickets. Payment terms: full amount at order. Approved by Binyam (owner).

**Delivery channel.** `owner_by_hand`.

| Claim | What it says | Evidence |
|---|---|---|
| `spec-clinic:C1` | It uses the same discovery the harness used with its clients: asking the people who own each rule and recording each answer with who said it. | [CLAIMS.md](https://github.com/BiniLemma/verified-delivery-harness/blob/main/CLAIMS.md) (claims C4 and C5, conversations/) |

**What it does not do.**

- Spec Clinic does not write or change code.

## Prices during the submitted sales week

On simulated day 3 the owner raised the harness price from $450 to $480 per accepted change (pilot $2,250 to $2,400). That was a change to the product entry (version 1.0.0 to 1.2.0; the template edit on day 2 made 1.1.0), recorded in `results/sales-week/registry-history.json`. This page shows the entry as committed: the starting prices.
