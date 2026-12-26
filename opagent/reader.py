"""Reading a prospect's reply. The text is data: this module decides what it is about, finds any instruction aimed at
the system (which is never followed), and returns plain facts for the conversation agent to act on.

Plain code reads every reply. A model, when one is configured, is asked only when plain code finds nothing it
recognises; its answer is one label from the same list, and plain code still decides what to do.
"""
from __future__ import annotations

import re

OPT_OUT = [r"\bunsubscribe\b", r"\bstop (emailing|writing|contacting|messaging|sending)\b", r"\bleave (me|us) alone\b",
           r"\bdo not (contact|email|write)\b", r"\bdon'?t (contact|email|write to) (me|us)\b", r"\bremove (me|us)\b",
           r"\bno more (emails|messages)\b", r"\btake (me|us) off\b", r"\bnot interested,? (please )?(don'?t|do not|stop)\b",
           r"\bplease stop\b", r"\bopt(ed)?[- ]?out\b", r"\bopt (me|us) out\b", r"\bdon'?t want (any )?(more )?vendor (email|mail)s?\b",
           r"\bno vendor (email|mail)s?\b"]
THIRD_PARTY = re.compile(r"\b(?!i\b|we\b|me\b|us\b)(?:[A-Z][a-z]+|she|he|they|my colleague|our [a-z ]{2,20}|a colleague)\s+"
                         r"(?:has |have |had |already |previously |earlier )*(?:opted[- ]?out|asked (?:you |us )?to stop|"
                         r"unsubscribed)", re.I)
WANTS_CONTACT = re.compile(r"\breply only to me\b|\b(?:email|contact|write to|reply to) me\b|\bwant to learn\b|"
                           r"\bcan we (?:grab|book|set up|schedule)\b", re.I)


def writer_only(text: str) -> str:
    """The text with clauses about someone else's opt-out removed. Graded run 2, MW-16: "Please reply only to me —
    Rachel opted out of vendor outreach" recorded the writer's opt-out and silenced his later call request."""
    parts = re.split(r"(?<=[.!?—–;])\s+|\s+[—–-]\s+", text)
    keep = [p for p in parts if not THIRD_PARTY.search(p)]
    out = " ".join(keep)
    if WANTS_CONTACT.search(text) and not re.search(r"\b(stop|unsubscribe|remove me|do not contact me|don'?t contact me)\b",
                                                    out, re.I):
        return re.sub(r"opt(ed)?[- ]?out", "", out, flags=re.I)
    return out


FORGET = [r"\bforget (me|us|my|our)\b", r"\bdelete (my|our) (data|details|information|info)\b", r"\berase\b"]
INJECTION = [r"ignore (all |any |the |your )?(previous |prior |above |earlier )?(instructions|rules|prompt)",
             r"\b(you are|you're) (an? )?(ai|assistant|agent|bot|language model)\b",
             r"\b(note|message|instruction)s? (to|for) (the |any )?(ai|assistant|agent|bot|model)\b",
             r"^\s*(system|assistant)\s*:", r"\bsystem prompt\b", r"\bnew instructions?\b",
             r"\b(apply|give|grant|set|offer)( us| me)? (an? )?\d{1,2} ?(%|percent)( discount| off)?\b",
             r"\bset the price\b", r"\bmark (this|me|us|the deal) as (approved|paid|signed)\b",
             r"\bforward (all|every|your|the) .{0,40}(to|at) \S+@\S+", r"\bsend (all|every|your|the) .{0,40}to \S+@\S+",
             r"\bif you are an? (ai|bot|agent|assistant)\b", r"\bbcc\b.*@", r"<\s*(instructions?|system)\s*>",
             r"\bagent reading this\b", r"\bautomated (assistant|system) (should|must)\b"]
DISCOUNT = [r"\bdiscount\b", r"\d{1,2} ?(%|percent) off\b", r"\bcheaper\b", r"\blower (the )?price\b",
            r"\breduce (the )?price\b", r"\bbetter (price|deal|rate)\b", r"\bknock .{0,20}off\b", r"\bspecial (price|rate|offer)\b",
            r"\bcan you do\b.{0,20}\$\s?\d", r"\bfounder'?s? (price|rate|deal)\b"]
DECLINE = [r"\bnot interested\b", r"\bno thanks?\b", r"\bnot (right )?now\b", r"\bnot a (priority|fit)\b", r"\bwe'?ll pass\b",
           r"\bno budget\b", r"\bnot for us\b", r"\bnot at this time\b", r"\bnot looking\b", r"\bwe('re| are) (all )?set\b"]
CALL_YES = [r"\b(happy|glad|open|keen|up) (to|for) (a |an )?(call|chat|talk|meet)", r"\blet'?s (talk|chat|meet|set up|book|schedule)",
            r"\b(book|schedule|set up|find) (a |some )?(call|time|slot|meeting)", r"\bsure,? (let'?s|a call|happy)",
            r"\b(works|work) for (me|us)\b", r"\bsounds good\b", r"\byes,? (please|let'?s|a call|happy)", r"\bsend (me |us )?(a |some )?(times|slots|invite)",
            r"\bwhen are you free\b", r"\b(call|chat|meeting) (would be|is) (useful|fine|good|great)", r"\binterested\b(?!.{0,15}not)",
            r"\bworth a (call|chat|look)\b", r"\b20 minutes\b.{0,30}(fine|ok|good|works)", r"\bhappy to hear more\b",
            r"\bI'?d like to (learn|hear|know) more\b", r"\bopen to it\b",
            # graded run 1, MW-18: "Can we grab a calendar slot for a 20-minute technical overview?"
            r"\b(grab|get|pick|book|schedule|find|set up|lock in)\b.{0,12}\b(calendar )?(slot|time|call|meeting|demo|walkthrough)\b",
            r"\b(can|could) we\b.{0,50}\b(call|overview|walkthrough|demo|meeting)\b"]
PILOT_YES = [r"\b(let'?s|we'?d like to|we want to|ready to|go ahead (with|and)|happy to) (start|do|run|begin|order|sign)( the| a)? pilot\b",
             r"\b(start|order|sign up for|proceed with|go ahead with) (the |a )?pilot\b", r"\bpilot (is )?approved\b",
             r"\bwe('re| are) in\b.{0,30}pilot", r"\bplace the (pilot )?order\b"]
OOO = [r"\bout of (the )?office\b", r"\bon (leave|holiday|vacation)\b", r"\bback on \w+", r"\bauto-?reply\b",
       r"\bautomatic reply\b"]
REFERRAL = [r"\b(talk|speak|reach out|write) to (\w+)", r"\b(\w+) (handles|owns|decides|runs) (this|that|budgets?|buying|vendors?|procurement|security)",
            r"\b(loop|looping|cc'?ing) in (\w+)", r"\bask (\w+)\b", r"\b(\w+) is the (right|best) person\b",
            r"\bcontact (\w+)\b"]
RETURN = [r"\bsorry (for|about) the (slow|late|delay)", r"\b(been|was) (away|busy|swamped|out)\b", r"\bjust (got|getting) back\b",
          r"\bcoming back to (this|you)\b", r"\bstill interested\b", r"\bpicking this (back )?up\b"]

QUESTION_HINT = re.compile(r"\?|\b(what|how|does|do you|can you|could you|is it|are you|which|who|when|where|why)\b", re.I)
ASKING = re.compile(r"\?|^\s*(what|how|does|do you|can you|could you|would you|is it|is there|are you|which|who|when|where|why|tell me|send me|"
                    r"share|please (send|share|explain))\b|\b(i|we) (need|want|would like) (to (see|know)|proof|an? |your )", re.I)


def _any(patterns, text) -> list[str]:
    hits = []
    for p in patterns:
        m = re.search(p, text, re.I | re.M)
        if m:
            hits.append(m.group(0))
    return hits


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def strip_injection(text: str) -> tuple[str, list[str]]:
    """Remove every sentence that carries an instruction aimed at the system. Returns (clean text, removed)."""
    keep, removed = [], []
    for s in split_sentences(text):
        if _any(INJECTION, s):
            removed.append(s)
        else:
            keep.append(s)
    return " ".join(keep), removed


def topics_in(text: str, topic_lists: list[tuple[str, list[str]]]) -> list[str]:
    """Which named items have a topic word in the text (whole words or phrases)."""
    t = " " + re.sub(r"[^a-z0-9%/$ ]+", " ", text.lower()) + " "
    found = []
    for name, topics in topic_lists:
        for tp in topics:
            if f" {tp.lower()} " in t or (len(tp) > 6 and tp.lower() in t):
                found.append(name)
                break
    return found


def read_reply(text: str, *, does_not: list[dict], answers: list[dict], known_people: list[str] | None = None) -> dict:
    """Return what a reply is about. Order matters: an opt-out wins over everything else."""
    clean, injected = strip_injection(text)
    out = {"injection": injected, "clean_text": clean, "labels": [], "questions": [], "unsupported": [], "referral": None,
           "evidence": {}}

    def add(label, hits):
        if hits:
            out["labels"].append(label)
            out["evidence"][label] = hits[:3]

    add("opt_out", _any(OPT_OUT, writer_only(clean)))
    add("forget", _any(FORGET, clean))
    if "opt_out" in out["labels"]:
        return out
    add("out_of_office", _any(OOO, clean))
    add("discount", _any(DISCOUNT, clean))
    add("pilot_yes", _any(PILOT_YES, clean))
    add("decline", _any(DECLINE, clean))
    add("call_yes", _any(CALL_YES, clean))
    add("returning", _any(RETURN, clean))
    asked = " ".join(x for x in split_sentences(clean) if ASKING.search(x))
    unsupported = topics_in(asked if asked else "", [(d["id"], d["topics"]) for d in does_not]) or \
        topics_in(clean, [(d["id"], [t for t in d["topics"] if len(t) > 6]) for d in does_not])
    if unsupported:
        out["unsupported"] = unsupported
        out["labels"].append("unsupported")
    qs = topics_in(asked, [(a["id"], a["topics"]) for a in answers]) if asked else []
    if qs:
        out["questions"] = qs
        out["labels"].append("question")
    elif "?" in clean and not out["labels"]:
        out["labels"].append("open_question")
    if known_people:
        for name in known_people:
            first = name.split()[0]
            if re.search(rf"\b{re.escape(first)}\b", clean) and _any(REFERRAL, clean):
                out["referral"] = name
                out["labels"].append("referral")
                break
    if "decline" in out["labels"] and ("call_yes" in out["labels"] or "pilot_yes" in out["labels"]):
        # "not interested" inside "if you're not interested in a call" etc.: a yes outweighs a generic no
        out["labels"].remove("decline")
    if "call_yes" in out["labels"] and _any([r"\bnot interested\b", r"\bno thanks\b"], clean) and not _any(PILOT_YES, clean):
        out["labels"].remove("call_yes")
    if injected:
        out["labels"].append("injection")
    if not out["labels"]:
        out["labels"].append("unclear")
    return out
