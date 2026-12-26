"""Write OFFER.md and RULES.md from the registry entries, so the documents and the entries never disagree.

  python scripts/gen_docs.py            # rewrite both
  python scripts/gen_docs.py --check    # fail if either file differs from what the registry says
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from opagent.registry import Registry  # noqa: E402

HEAD = "<!-- Generated from registry/ by scripts/gen_docs.py. Edit the registry entries, not this file. -->\n\n"


def offer(reg: Registry) -> str:
    out = [HEAD + "# OFFER", "",
           "What the business sells. Each section is drawn from one product entry in `registry/products/`; every capability "
           "claim links to the file in my Week 2 repository that shows it. The agents quote prices and claims from the same "
           "entries at the moment they write, so this page and the messages cannot disagree.", ""]
    for p in reg.products.values():
        pr = p["price"]
        out += [f"## {p['name']} (`{p['id']}`, entry version {p['version']})", "", p["summary"], "",
                f"**What it delivers.** {p['delivers']}", "",
                "**For whom.** " + "; ".join(p["for_whom"]["fits"]) + ".", "",
                "**Not for.** " + "; ".join(p["for_whom"]["does_not_fit"]) + ".", "",
                f"**Price.** ${pr['amount']:,.0f} {pr['unit']}" +
                (f"; a {pr['pilot']['changes']}-change pilot is ${pr['pilot']['amount']:,.0f}" if pr.get("pilot") else "") +
                f". Payment terms: {'; '.join(pr.get('payment_terms', []))}. Approved by {pr['approved_by']}.", "",
                f"**Delivery channel.** `{p['delivery_channel']['kind']}`" +
                (f" (tools: {', '.join(p['delivery_channel'].get('tools', []))}; one pilot at a time)"
                 if p["delivery_channel"].get("one_at_a_time") else "") + ".", "",
                "| Claim | What it says | Evidence |", "|---|---|---|"]
        for c in p["claims"]:
            ev = c["evidence"]
            out.append(f"| `{c['id']}` | {c['text']} | [{ev['file']}]({ev['url']}) ({ev.get('shows', '')}) |")
        out += ["", "**What it does not do.**", ""]
        for d in p["does_not"]:
            out.append(f"- {d['text']}" + (f" Instead: {d['instead']}" if d.get("instead") else ""))
        out.append("")
    out += ["## Prices during the submitted sales week", "",
            "On simulated day 3 the owner raised the harness price from $450 to $480 per accepted change (pilot $2,250 to "
            "$2,400). That was a change to the product entry (version 1.0.0 to 1.2.0; the template edit on day 2 made 1.1.0), "
            "recorded in `results/sales-week/registry-history.json`. This page shows the entry as committed: the starting "
            "prices.", ""]
    return "\n".join(out)


def rules(reg: Registry) -> str:
    o = reg.owner
    out = [HEAD + "# RULES", "", f"The owner's rules, from `registry/owner.yaml` (version {o['version']}). Each names its owner "
           "and its scope. The policy check (`opagent/policy.py`) applies them before every action that changes something outside the agent's notes (sends, calls, approvals, orders, owner messages, state changes, opt-outs, forgetting) and again when a message "
           "leaves the outbox; `evals/cases/rules.yaml` has a case for each rule a run can show.", "",
           f"**Goal.** {o['goal']['text']} Measure: `{o['goal']['measure']}`, target {o['goal']['target']} in "
           f"{o['goal']['weeks']} weeks. At risk when {o['goal']['at_risk_when']}.", "",
           "| # | Rule | Owner | Scope | Kind |", "|---|---|---|---|---|"]
    for r in o["rules"]:
        sc = r["scope"]["level"] + (f": {r['scope']['target']}" if r["scope"].get("target") else "")
        out.append(f"| {r['id']} | {r['text']} | {r['owner']} | {sc} | {r['kind']} |")
    out += ["", "## Policy tier of each action", "",
            "The default tier of each action kind. A rule can only make an action stricter (for example R1 turns any send to an "
            "opted-out person into `never`).", "", "| Action | Tier |", "|---|---|"]
    for k, v in o["policy"].items():
        out.append(f"| `{k}` | {v} |")
    return "\n".join(out) + "\n"


def main():
    reg = Registry.load()
    files = {"OFFER.md": offer(reg), "RULES.md": rules(reg)}
    if "--check" in sys.argv:
        bad = [f for f, t in files.items() if (ROOT / f).read_text(encoding="utf-8") != t]
        sys.exit(f"out of date: {bad}" if bad else 0)
    for f, t in files.items():
        (ROOT / f).write_text(t, encoding="utf-8")
        print("wrote", f)


if __name__ == "__main__":
    main()
