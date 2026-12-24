"""Job 2's AI step for one account: prompt, JSON answer, code checks, one retry.

The AI decides; code only checks the answer before it is saved:
  - the JSON parses, every field is filled, `risk` and `pattern` are allowed values
  - `pattern` and `risk` agree (travel, VPN or proxy -> low; roaming or another person, possible unauthorised
    access -> high)
  - the travel check and the risk agree (too fast to travel -> high risk)
  - a warning sign on the card (a Tor, cloud or shared-brief IP) -> possible unauthorised access, high risk
  - every number and time in summary / evidence appears on the card; in travel_check / reason a number may also be
    a travel time from general knowledge ("about 17 hours by air")
If the AI still breaks one of the two review rules after its retry (a warning sign; too fast to travel), code sets
the risk to high and says so in the check note.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.llm_client import LlmClient, LlmError

PROMPT_VERSION = "ipw-2026-12-24.7"
RISKS = ["high risk", "low risk"]
PATTERNS = ["travel", "VPN or proxy", "roaming or another person", "possible unauthorised access"]
# The risk each pattern must have.
PATTERN_RISK = {
    "travel": "low risk",
    "VPN or proxy": "low risk",
    "roaming or another person": "high risk",
    "possible unauthorised access": "high risk",
}
# The AI's own travel check. "roaming possible" and "does not fit" mean too fast to travel: never low risk.
TRAVEL_FITS = ["fits", "roaming possible", "VPN or server", "does not fit", "one country"]
TOO_FAST = ("roaming possible", "does not fit")
AVOID = ["hacker", "attacker", "criminal", "fraudster"]

SYSTEM = """You help a bank decide whether a mobile-banking account may have been used by someone other than the
customer. You get the facts about one account for one night, worked out by code from the bank's log and published
IP lists. Judge from these facts and general knowledge of geography and networks only.

What the facts mean:
- Country and network owner come from an IP database and describe the network the connection came from.
- "Other accounts on this IP: N": normal, because mobile networks and homes share IPs.
- "Flagged: used briefly by many accounts": many accounts each touched this IP for a few events, the trace of a
  tool trying passwords on many accounts.
- "On the Tor exit list": the connection came through Tor, a network that hides where a connection comes from.
- "In a published cloud range": the connection came from a cloud server (Amazon or Google), not a phone
  or home internet.
- "N min after the previous country": minutes between the last event in one country and the first in the next.

Where the device was:
- A country's mobile networks and home internet providers mean the device was in that country. Moving between
  them in two countries needs real travel time; a flight between far-apart countries takes hours.
- A phone abroad can keep its home-country mobile network (roaming). So when a home-country mobile network and a
  foreign network follow each other faster than travel allows, the facts cannot tell one roaming phone from two
  people. Home internet and fixed lines do not roam.
- VPN, proxy and hosting companies run servers; their IPs do not show where the person is.

Warning signs: an IP flagged as used briefly by many accounts; a Tor IP; a cloud IP; many different IPs in
several countries, each used for one or a few events within minutes of each other.

Step 1, travel check, one or two sentences: take the change of country hardest to explain by travel. Name the
kind of network on each side (mobile network, home internet, VPN or hosting company, cloud server, or Tor) and give
the typical fastest travel time between the two countries (neighbouring countries can also be crossed by road).
Compare: if the minutes between the countries are more than the travel time, travel_fit is "fits". Set travel_fit:
- "fits": one person could travel in that time;
- "roaming possible": too fast to travel, and one side is a home-country mobile network;
- "VPN or server": one side is a VPN, proxy, hosting or cloud IP;
- "does not fit": too fast to travel, and neither roaming nor a server explains it;
- "one country": the account was in one country only.
Step 2, pattern:
- "travel": travel_fit is "fits" or "one country", and no warning sign;
- "VPN or proxy": VPN, proxy or hosting IPs, and no warning sign;
- "roaming or another person": travel_fit is "roaming possible", and no warning sign;
- "possible unauthorised access": a warning sign, or travel_fit is "does not fit".
Step 3, risk: "low risk" for "travel" and "VPN or proxy"; "high risk" for the other two.

Writing rules:
- Write for a bank manager with no IT background, in plain, professional English. Say "cloud server" for a
  cloud IP, "anonymity network (Tor)" for Tor, "an address shared by many quick logins" for the flag,
  "internet address" for IP, "mobile network", "home internet" or "VPN company" (with its name) for a provider,
  "app activities" for events. Never write "exit node", "operator network", "published range", "ASN" or "IP 3".
- Do not accuse the customer. Do not use words such as "hacker" or "attacker".
- In evidence and summary, copy numbers and times exactly from the facts; do not calculate new ones. Travel
  times from general knowledge go only in travel_check and reason, as approximate ("about 17 hours by air").

Answer in JSON:
- travel_check: one or two sentences (step 1)
- travel_fit: "fits", "roaming possible", "VPN or server", "does not fit" or "one country"
- evidence: 2 or 3 short facts that decide it, each with its numbers or times
- reason: one sentence, why this pattern fits best
- pattern: "travel", "VPN or proxy", "roaming or another person" or "possible unauthorised access"
- risk: "high risk" or "low risk"
- summary: one sentence, what happened on the account"""

SCHEMA = {
    "type": "object",
    "properties": {
        "travel_check": {"type": "string"},
        "travel_fit": {"type": "string", "enum": TRAVEL_FITS},
        "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 3},
        "reason": {"type": "string"},
        "pattern": {"type": "string", "enum": PATTERNS},
        "risk": {"type": "string", "enum": RISKS},
        "summary": {"type": "string"},
    },
    "required": ["travel_check", "travel_fit", "evidence", "reason", "pattern", "risk", "summary"],
    "additionalProperties": False,
}

FIELDS = list(SCHEMA["required"])
COUNTRIES = re.compile(r"IPs? in (\d+) countr")  # the card's "Events: N from M IPs in K countries" line
FLAGS = re.compile(r"Tor exit IPs: (\d+); published cloud IPs: (\d+); IPs used briefly by many accounts: (\d+)")


GAP = re.compile(r"(\d+)\s*(?:-\s*)?min(?:ute)?s?\b(?!\s+by\b)", re.IGNORECASE)


def gap_longer_than_travel(travel_check: str, card: str) -> tuple[int, int] | None:
    """(gap, travel time) in minutes when every gap the travel check quotes from the card is at least the longest
    travel time it gives, i.e. its own numbers say the change fits travel. None when it cannot tell."""
    on_card = numbers(card)
    gaps = [int(g) for g in GAP.findall(travel_check) if g in on_card]
    travel = []
    for m in TRAVEL_TIME.finditer(travel_check):
        values = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", m.group(0))]
        travel.append(max(values) * (1 if re.search(r"min", m.group(0), re.IGNORECASE) else 60))
    if not gaps or not travel or min(gaps) < max(travel):
        return None
    return min(gaps), round(max(travel))


def warning_signs(card: str) -> list[str]:
    """The flags on the card's "Flags:" line that are warning signs (each one means high risk)."""
    found = FLAGS.search(card)
    if not found:
        return []
    names = ["a Tor IP", "a cloud IP", "an IP used briefly by many accounts"]
    return [name for name, count in zip(names, found.groups(), strict=True) if int(count)]


NUMBER = re.compile(r"\d{1,2}:\d{2}|\d[\d,]*(?:\.\d+)?")
# A travel time from general knowledge: "about 17 hours", "1.5-2 hours", "30 minutes by road". Only these numbers in
# travel_check (and the reason) may be missing from the card.
TRAVEL_TIME = re.compile(
    r"\d+(?:\.\d+)?(?:\s*(?:-|–|to)\s*\d+(?:\.\d+)?)?\s*(?:hours?|hrs?\b|h\b|"
    r"min(?:ute)?s?\s+by\s+(?:air|plane|flight|road|car|land|train|ferry|boat))",
    re.IGNORECASE,
)


def numbers(text: str) -> set[str]:
    """Numbers and HH:MM times in a text, normalised: '1,180' -> '1180', '09:05' -> '09:05', '9:05' -> '09:05'."""
    found = set()
    for token in NUMBER.findall(text):
        if ":" in token:
            h, m = token.split(":")
            found.add(f"{int(h):02d}:{m}")
        else:
            token = token.replace(",", "").rstrip(".")
            if "." in token:
                token = token.rstrip("0").rstrip(".")
            found.add(str(int(token)) if token.isdigit() else token)
    return found


def parse(text: str) -> dict | None:
    """The JSON answer; tolerates text or code fences around it (the last {...} block wins)."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    for start in [m.start() for m in re.finditer(r"\{", text)][::-1]:
        try:
            data = json.loads(text[start : text.rindex("}") + 1])
            if isinstance(data, dict) and "risk" in data:
                return data
        except (json.JSONDecodeError, ValueError):
            continue
    return None


def normalise(data: dict) -> dict:
    """Fix harmless differences (case, 'high' for 'high risk', evidence as one string)."""
    out = dict(data)
    risk = str(out.get("risk", "")).strip().lower().replace("_", " ")
    out["risk"] = {"high": "high risk", "low": "low risk"}.get(risk, risk)
    pattern = str(out.get("pattern", "")).strip()
    out["pattern"] = next((p for p in PATTERNS if p.lower() == pattern.lower()), pattern)
    fit = str(out.get("travel_fit", "")).strip()
    out["travel_fit"] = next((t for t in TRAVEL_FITS if t.lower() == fit.lower()), fit)
    evidence = out.get("evidence")
    if isinstance(evidence, str):
        evidence = [e.strip(" -•") for e in re.split(r"\n|; ", evidence) if e.strip(" -•")]
    out["evidence"] = [str(e).strip() for e in (evidence or []) if str(e).strip()][:3]
    for key in ("summary", "reason", "travel_check"):
        out[key] = str(out.get(key) or "").strip()
    return {key: out[key] for key in FIELDS}


def problems(answer: dict, card: str) -> list[str]:
    """What is wrong with an answer, in words the model (and the analyst) can act on. Empty = passed."""
    issues = []
    if answer["risk"] not in RISKS:
        issues.append(f"risk must be one of {', '.join(RISKS)} (got {answer['risk']!r})")
    if answer["pattern"] not in PATTERNS:
        issues.append(f"pattern must be one of {', '.join(PATTERNS)} (got {answer['pattern']!r})")
    elif answer["pattern"] in PATTERN_RISK and answer["risk"] in RISKS:
        need = PATTERN_RISK[answer["pattern"]]
        if answer["risk"] != need:
            issues.append(f"the pattern {answer['pattern']!r} needs risk {need!r}, not {answer['risk']!r}")
    if answer["travel_fit"] not in TRAVEL_FITS:
        issues.append(f"travel_fit must be one of {', '.join(TRAVEL_FITS)} (got {answer['travel_fit']!r})")
    elif answer["travel_fit"] in TOO_FAST and answer["risk"] == "low risk":
        issues.append(f"your travel check says {answer['travel_fit']!r} (too fast to travel), so the risk is high")
    elif answer["travel_fit"] == "one country" and (countries := COUNTRIES.search(card)) and countries[1] != "1":
        issues.append(f"the facts show {countries[1]} countries, so travel_fit cannot be 'one country'")
    elif answer["travel_fit"] in TOO_FAST and (countries := COUNTRIES.search(card)) and countries[1] == "1":
        issues.append("the facts show one country only, so travel_fit is 'one country'")
    elif answer["travel_fit"] in TOO_FAST and (slow := gap_longer_than_travel(answer["travel_check"], card)):
        gap, travel = slow
        issues.append(
            f"your travel check gives a gap of {gap} min and a travel time of about {travel} min: the gap is longer,"
            " so travel_fit is 'fits'"
        )
    signs = warning_signs(card)
    if signs and (answer["risk"] == "low risk" or answer["pattern"] != "possible unauthorised access"):
        issues.append(
            f"the facts show {' and '.join(signs)}, a warning sign, so the pattern is 'possible unauthorised access'"
            " and the risk is high"
        )
    for key in ("summary", "reason", "travel_check"):
        if not answer[key]:
            issues.append(f"{key} is empty")
    if len(answer["evidence"]) < 2:
        issues.append("evidence needs 2 or 3 facts")
    # Evidence and summary hold facts only. The travel check holds the AI's general-knowledge travel time, which the
    # reason may repeat.
    allowed = numbers(card) | {"0", "1", "2"}
    travel_times = numbers(" ".join(m.group(0) for m in TRAVEL_TIME.finditer(answer["travel_check"])))
    unknown = numbers(" ".join([answer["summary"], *answer["evidence"]])) - allowed
    unknown |= numbers(" ".join([answer["reason"], answer["travel_check"]])) - allowed - travel_times
    if unknown:
        issues.append("these numbers or times are not in the facts: " + ", ".join(sorted(unknown)))
    text = " ".join([answer["travel_check"], answer["summary"], answer["reason"], *answer["evidence"]])
    words = [w for w in AVOID if re.search(rf"\b{w}s?\b", text, re.IGNORECASE)]
    if words:
        issues.append("do not use the words " + ", ".join(words))
    return issues


def apply_rules(answer: dict, card: str) -> list[str]:
    """The bank's two review rules, applied by code if the AI still breaks them after the retry: a warning sign on
    the card, or a change of country too fast to travel, always means high risk. Returns notes for the analyst."""
    signs = warning_signs(card)
    if signs and (answer["risk"] != "high risk" or answer["pattern"] != "possible unauthorised access"):
        answer["risk"], answer["pattern"] = "high risk", "possible unauthorised access"
        return [f"set to high risk by rule: the facts show {' and '.join(signs)}"]
    if answer["travel_fit"] in TOO_FAST and answer["risk"] != "high risk":
        answer["risk"] = "high risk"
        if answer["pattern"] not in PATTERN_RISK or PATTERN_RISK[answer["pattern"]] != "high risk":
            roaming = answer["travel_fit"] == "roaming possible"
            answer["pattern"] = "roaming or another person" if roaming else "possible unauthorised access"
        return [f"set to high risk by rule: the travel check says {answer['travel_fit']!r}"]
    return []


@dataclass
class Verdict:
    risk: str  # high risk | low risk | not assessed (the AI gave no valid answer)
    pattern: str
    summary: str
    evidence: list[str]
    reason: str
    check_note: list[str] = field(default_factory=list)  # problems that remained after the retry
    status: str = "ok"  # ok | checks_failed | ai_failed
    retries: int = 0
    calls: int = 0
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    travel_check: str = ""  # the AI's travel-time check, from general knowledge (not from the log)
    travel_fit: str = ""  # its outcome: fits | roaming possible | VPN or server | does not fit | one country

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _ask(client: LlmClient, card: str, max_tokens: int, feedback: str = "") -> tuple[dict | None, dict]:
    user = "Facts:\n" + card
    if feedback:
        user += "\n\nYour previous answer had problems: " + feedback + ". Answer again, fixing them."
    reply = client.chat(SYSTEM, user, think=False, schema=SCHEMA, max_tokens=max_tokens)
    meta = {
        "seconds": reply.seconds,
        "prompt_tokens": reply.prompt_tokens,
        "completion_tokens": reply.completion_tokens,
        "cut_off": reply.finish_reason == "length",
    }
    data = parse(reply.text)
    return (normalise(data) if data else None), meta


def analyse(client: LlmClient, card: str, *, max_tokens: int) -> Verdict:
    """One account: ask, check, retry once with the problems named."""
    stats = {"calls": 0, "seconds": 0.0, "prompt_tokens": 0, "completion_tokens": 0}

    def ask(feedback: str = "") -> tuple[dict | None, list[str]]:
        try:
            answer, meta = _ask(client, card, max_tokens, feedback)
        except LlmError as error:
            return None, [str(error)]
        stats["calls"] += 1
        for key in ("seconds", "prompt_tokens", "completion_tokens"):
            stats[key] += meta[key]
        if answer is None:
            return None, ["the answer was cut off (raise LLM_MAX_TOKENS)" if meta["cut_off"] else "not valid JSON"]
        return answer, problems(answer, card)

    answer, issues = ask()
    retries = 0
    if issues:
        retries = 1
        again, again_issues = ask("; ".join(issues))
        if again is not None and (answer is None or len(again_issues) <= len(issues)):
            answer, issues = again, again_issues

    if answer is None or answer["risk"] not in RISKS:  # no usable decision: not assessed, retried on the next run
        return Verdict(
            "not assessed",
            "",
            "The AI could not give a valid answer for this account.",
            [],
            "Run job 2 again to retry, or review the facts on this page by hand.",
            issues,
            "ai_failed",
            retries,
            **stats,
        )
    if answer["pattern"] not in PATTERNS:
        answer["pattern"] = ""
    issues += apply_rules(answer, card)
    return Verdict(
        **answer,
        check_note=issues,
        status="checks_failed" if issues else "ok",
        retries=retries,
        **stats,
    )
