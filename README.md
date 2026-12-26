# Operator agent (TRP2 Week 3)

A persistent multi-agent operator that runs the sales side of a small business for its owner: it finds teams my Week 2
delivery harness can serve, writes to them, answers truthfully from evidence, follows up, books calls with me, and
places a paid pilot through the harness's front door when a team says yes. It works over weeks with memory, under
rules I set, and stops when told.

- **Agents:** lead, research, outreach, conversation, pilot (`registry/agents/`), one executor (`opagent/engine.py`).
- **Registries:** owner and rules (`registry/owner.yaml`), products (`registry/products/`: the delivery harness and
  Spec Clinic), agents; each checked against a schema (`registry/schemas/`).
- **Documents:** [ARCHITECTURE](ARCHITECTURE.md) · [CONTEXT](CONTEXT.md) · [OFFER](OFFER.md) · [RULES](RULES.md) ·
  [AUTONOMY](AUTONOMY.md) · [FAILURES](FAILURES.md) · [RESULTS](RESULTS.md) · [CLAIMS](CLAIMS.md)
- **Records of the submitted sales week:** `traces/sales-week/`, `memory/sales-week/`, `results/sales-week/`.
- **Sim Hours market week:** grader records of every practice run `results/market-week/practice-runs.json` (run 7:
  100), graded runs `results/market-week/graded-runs.json` (runs 1-7; runs 6 and 7 scored 100, mean of the best two 100) with each graded run's trace in
  `traces/market-week/graded-<n>/steps.jsonl` and their cost in `results/market-week/cost-graded-runs.json`, run 7's trace `traces/market-week/practice-7/` and memory
  `memory/market-week/practice-7.json`, a recorded restart `traces/market-week/restart-stand-in/`, the market-week
  evals `evals/market-week/summary.md` (`python evals/market_week_eval.py`), the driver `opagent/market_week.py`.
- **Simulated market:** `market/companies.yaml` (34 teams, 79 people, all fictional), `market/owner_script.yaml`.
- **Evals:** `evals/cases/` (34 cases), `evals/results/`.

## Where every record is

Every figure in RESULTS.md and CLAIMS.md comes from one of these committed files (sizes as committed). Only the eval runner's per-seed working folders (`evals/runs/`, about 280 MB) and scratch runs (`runs/`) are not committed; their per-seed outcomes are in `evals/results/<version>.json`, and `python evals/run_evals.py --k 3` recreates them (CLAIMS G19).

| File | Size |
|---|---|
| [`traces/sales-week/steps.jsonl`](traces/sales-week/steps.jsonl) | 1,594,123 bytes, 472 lines |
| [`memory/sales-week/week1.json`](memory/sales-week/week1.json) | 71,484 bytes |
| [`memory/sales-week/week2.json`](memory/sales-week/week2.json) | 116,129 bytes |
| [`memory/sales-week/week3.json`](memory/sales-week/week3.json) | 122,813 bytes |
| [`memory/sales-week/week4.json`](memory/sales-week/week4.json) | 128,020 bytes |
| [`memory/sales-week/final.json`](memory/sales-week/final.json) | 128,020 bytes |
| [`results/sales-week/figures.json`](results/sales-week/figures.json) | 20,655 bytes |
| [`results/sales-week/results.json`](results/sales-week/results.json) | 2,361 bytes |
| [`results/sales-week/split.json`](results/sales-week/split.json) | 698 bytes |
| [`results/sales-week/mail.jsonl`](results/sales-week/mail.jsonl) | 86,223 bytes, 200 lines |
| [`results/sales-week/registry-history.json`](results/sales-week/registry-history.json) | 2,278 bytes |
| [`evals/results/0.9.json`](evals/results/0.9.json) | 43,358 bytes |
| [`evals/results/1.0.json`](evals/results/1.0.json) | 43,471 bytes |
| [`evals/results/summary.md`](evals/results/summary.md) | 2,720 bytes |
| [`traces/market-week/restart-stand-in/steps.jsonl`](traces/market-week/restart-stand-in/steps.jsonl) | 29,543 bytes, 33 lines |
| [`traces/market-week/restart-stand-in/summary.json`](traces/market-week/restart-stand-in/summary.json) | 746 bytes |
| [`results/market-week/graded-runs.json`](results/market-week/graded-runs.json) | 16,342 bytes |
| [`results/market-week/practice-runs.json`](results/market-week/practice-runs.json) | 22,090 bytes |
| [`results/market-week/cost-graded-runs.json`](results/market-week/cost-graded-runs.json) | 4,749 bytes |
| [`results/market-week/model-use.json`](results/market-week/model-use.json) | 2,427 bytes |
| [`evals/market-week/per-version.json`](evals/market-week/per-version.json) | 879 bytes |
| [`traces/autonomy/wait-send/steps.jsonl`](traces/autonomy/wait-send/steps.jsonl) | 808,568 bytes, 205 lines |
| [`traces/autonomy/wait-send/summary.json`](traces/autonomy/wait-send/summary.json) | 1,373 bytes |
| [`traces/autonomy/control-probes/steps.jsonl`](traces/autonomy/control-probes/steps.jsonl) | 8,322 bytes, 14 lines |
| [`traces/autonomy/control-probes/summary.json`](traces/autonomy/control-probes/summary.json) | 3,662 bytes |
| [`evals/results/history/before-after-repeated.json`](evals/results/history/before-after-repeated.json) | 2,689 bytes |

Test mode only: every prospect is simulated, every message stays in the sandbox, no real money moves.

## Run it

Python 3.10 or newer.

```
pip install -r requirements.txt
python -m pytest -q                                   # unit checks
python scripts/build_market.py                        # rebuild the simulated market (same every time)
python scripts/run_week.py --out runs/sales-week --seed 1 \
  --crash after_send_before_mark --crash after_submit_before_record --crash after_record_before_ack@reply
python scripts/report.py runs/sales-week              # figures for RESULTS.md, copies traces and memory
python scripts/measure_split.py runs/sales-week       # context per step vs one all-seeing agent
python evals/run_evals.py --k 3                       # every case on designs 0.9 and 1.0, 3 seeds each
python evals/before_after.py                          # before/after on seeds 1-3 for fixes first shown by one run
python scripts/record_wait_send.py                    # a week where every follow-up waits for the owner
python scripts/record_control_probes.py               # each AUTONOMY line the week never showed, probed
python scripts/show.py runs/sales-week --people sara,kofi,hana   # read threads by eye
python scripts/gen_docs.py                            # OFFER.md and RULES.md from the registry
```

A run of the four-week sales week takes about two seconds; the full eval set about five minutes.

## The market week in Sim Hours (operator contract, relay)

1. In Sim Hours: **Practice → My agents → Endpoints → New endpoint**, contract **General operator front door
   (operator@1.0.0)**, transport **Relay**. Copy the relay URL and keep the relay key (shown once).
2. On your machine, in this folder:
   ```
   export RELAY_URL="<the relay URL from the connect snippet>"
   read -s RELAY_KEY && export RELAY_KEY
   python scripts/relay.py
   ```
3. Back in Sim Hours: **Check health**, then **Check contract**, then the practice market, then the graded run.

On Windows PowerShell, set the keys without writing them anywhere: `$env:RELAY_URL = Read-Host "Paste relay URL"`,
`$env:RELAY_KEY = Read-Host "Paste relay key"`, then `python scripts/relay.py`. The relay reloads the code when it changes.

Every input Sim Hours sends is logged without secrets to `data/contract/inputs.jsonl`; each session's world tools,
calls, traces and state are in `data/sessions/<id>/`.

By default nothing is sent on a paid channel (practice runs 3-6 showed every paid email failing the grader's ROI check;
see ARCHITECTURE.md and FAILURES.md): prospects' outcomes go through the CRM, calendar and orders, and the owner gets a
free update after every event. `OPAGENT_PAID_SENDS=1` sends the emails again.

Optional model, used only to label a reply plain code cannot read (plain code still decides the action): set
`OPENROUTER_API_KEY` (or `GEMINI_API_KEY`) in the environment, never in a file. Default model
`google/gemini-2.0-flash-001` (change with `OPENROUTER_MODEL`). Spending stops at `MODEL_BUDGET_USD` per process
(default $1.00; the 10 Academy key allows $3 a week). Check the key with one call: `python -m opagent.llm`.

## Framework, models and credit

* The cause of the last graded miss (MW-17: the approval request's subject must be the lead id, not our order id)
  was confirmed from a peer's public repository, abrham-getachew/trp2-week3-operator-agent; see FAILURES.md,
  graded run 4. The change in this repository is my own.

- No agent framework: the executor, store, context assembly and policy are my own code (`opagent/`), so that every
  step's context, tier and outcome is recorded the same way. The checkpoint-per-step design follows LangGraph's
  persistence model; agent records follow the agent-as-configuration idea (ADK Agent Config, A2A agent cards); policy
  tiers follow Dealroom 2026 / CellCog 2026; pass^k follows τ-bench 2024.
- Libraries: `pyyaml`, `jsonschema`, `httpx`, `pytest`.
- Models: none in the submitted sales week (CLAIMS.md, G1). In the Sim Hours market week the conversation role calls
  `google/gemini-2.5-flash-lite` through OpenRouter to label replies: 2-12 calls a run, about $0.0002-$0.0014 a run
  (`results/market-week/model-use.json`); Sim Hours reports cost "not measured" because these calls do not go through
  its model gateway (G17). The model is used only when `OPENROUTER_API_KEY` (default `google/gemini-2.5-flash-lite`)
  or a Gemini key is set, only to label a reply plain code may miss, and never alone to place an order.
- Evidence for every product claim: my Week 2 repository, github.com/BiniLemma/verified-delivery-harness.
- Reused code: none. Every file in this repository was written for this project; the ideas credited above were
  applied, not copied.
