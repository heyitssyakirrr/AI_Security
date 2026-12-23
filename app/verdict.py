"""Job 2's AI step for one user: prompt, JSON answer, code checks, one retry, second look with thinking.

The answer is checked by code before it is saved:
  - the JSON parses and every field is filled; `risk` is one of the three labels
  - every number and time in summary / evidence / why_not_the_other also appears in the card
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.llm_client import LlmClient, LlmError

PROMPT_VERSION = "ipw-2026-12-23.2"
RISKS = ["high risk", "unsure", "low risk"]

SYSTEM = """You help a bank analyst decide whether someone else may be using a customer's mobile-banking account.
You get facts worked out by code: the customer's IPs (country, city, network owner, tags), how many other
customers used each IP, a country timeline, and "Checks by code". Judge only these facts.

Work through these steps:
1. Signs of a second person:
   a. country changes marked TOO FAST (less time than travel needs) that do NOT involve a Malaysian mobile
      network (a roaming phone keeps its Malaysian IP abroad, so changes involving it are expected);
   b. an IP on the Tor exit list;
   c. an IP this customer used briefly that 20 or more other customers also used briefly (credential stuffing);
   d. many IPs in several far-apart countries within a short burst;
   e. a hosting or VPN company IP used together with sign a, c or d.
2. Innocent explanations:
   - a trip: the gap is at least the travel time the card gives (not marked TOO FAST);
   - a stay abroad on that country's phone, home or hotel networks;
   - a roaming phone (see 1a);
   - a VPN: hosting or VPN company IPs with no other sign.
   Normal, not a sign: being abroad; no other customers on an IP (a home line or a private phone IP); many
   other customers on a Malaysian mobile IP (phone networks share IPs); many IPs from phone networks.
3. Decide:
   - "high risk": a sign from step 1 that no innocent explanation fits;
   - "low risk": no sign from step 1;
   - "unsure": hosting or VPN company IPs with no other sign, or the facts fit both.

Copy every number and time exactly as written in the facts; do not calculate new ones. Write plainly; do not
accuse the customer.

Answer in JSON:
- evidence: 2 to 4 short facts from the card that decide it, each with its numbers or times
- risk: "high risk", "low risk" or "unsure"
- summary: one sentence, what happened
- why_not_the_other: for high risk, why it is not a traveller or VPN user; for low risk, why it is not someone
  else; for unsure, what is missing to decide
- suggested_check: one action for the analyst; "None needed." for low risk"""

SCHEMA = {
    "type": "object",
    "properties": {
        "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4},
        "risk": {"type": "string", "enum": RISKS},
        "summary": {"type": "string"},
        "why_not_the_other": {"type": "string"},
        "suggested_check": {"type": "string"},
    },
    "required": ["evidence", "risk", "summary", "why_not_the_other", "suggested_check"],
    "additionalProperties": False,
}

FIELDS = list(SCHEMA["required"])
NUMBER = re.compile(r"\d{1,2}:\d{2}|\d[\d,]*(?:\.\d+)?")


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
    evidence = out.get("evidence")
    if isinstance(evidence, str):
        evidence = [e.strip(" -•") for e in re.split(r"\n|; ", evidence) if e.strip(" -•")]
    out["evidence"] = [str(e).strip() for e in (evidence or []) if str(e).strip()][:4]
    for key in ("summary", "why_not_the_other", "suggested_check"):
        out[key] = str(out.get(key) or "").strip()
    return {key: out[key] for key in FIELDS}


def problems(answer: dict, card: str) -> list[str]:
    """What is wrong with an answer, in words the model (and the analyst) can act on. Empty = passed."""
    issues = []
    if answer["risk"] not in RISKS:
        issues.append(f"risk must be one of {', '.join(RISKS)} (got {answer['risk']!r})")
    for key in ("summary", "why_not_the_other", "suggested_check"):
        if not answer[key]:
            issues.append(f"{key} is empty")
    if len(answer["evidence"]) < 2:
        issues.append("evidence needs 2 to 4 facts")
    allowed = numbers(card) | {"0", "1", "2"}
    text = " ".join([answer["summary"], answer["why_not_the_other"], *answer["evidence"]])
    unknown = sorted(numbers(text) - allowed)
    if unknown:
        issues.append("these numbers or times are not in the facts: " + ", ".join(unknown))
    return issues


@dataclass
class Verdict:
    risk: str
    summary: str
    evidence: list[str]
    why_not_the_other: str
    suggested_check: str
    check_note: list[str] = field(default_factory=list)  # problems that remained after the retry
    status: str = "ok"  # ok | checks_failed | ai_failed
    retries: int = 0
    thinking_used: bool = False
    first_risk: str = ""  # the risk before the second look, if there was one
    calls: int = 0
    seconds: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


def _ask(client: LlmClient, card: str, think: bool, max_tokens: int, feedback: str = "") -> tuple[dict | None, dict]:
    user = "Facts:\n" + card
    if feedback:
        user += "\n\nYour previous answer had problems: " + feedback + ". Answer again, fixing them."
    reply = client.chat(SYSTEM, user, think=think, schema=None if think else SCHEMA, max_tokens=max_tokens)
    meta = {
        "seconds": reply.seconds,
        "prompt_tokens": reply.prompt_tokens,
        "completion_tokens": reply.completion_tokens,
    }
    data = parse(reply.text)
    return (normalise(data) if data else None), meta


def analyse(
    client: LlmClient, card: str, *, max_tokens: int, think_second_look: bool, think_max_tokens: int
) -> Verdict:
    """One user: ask, check, retry once with the problems; if unsure, a second look with thinking on."""
    stats = {"calls": 0, "seconds": 0.0, "prompt_tokens": 0, "completion_tokens": 0}

    def ask(think: bool, tokens: int, feedback: str = "") -> tuple[dict | None, list[str]]:
        try:
            answer, meta = _ask(client, card, think, tokens, feedback)
        except LlmError as error:
            return None, [str(error)]
        stats["calls"] += 1
        for key in ("seconds", "prompt_tokens", "completion_tokens"):
            stats[key] += meta[key]
        if answer is None:
            return None, ["the answer was not valid JSON"]
        return answer, problems(answer, card)

    answer, issues = ask(False, max_tokens)
    retries = 0
    if issues:
        retries = 1
        again, again_issues = ask(False, max_tokens, "; ".join(issues))
        if again is not None and (answer is None or len(again_issues) <= len(issues)):
            answer, issues = again, again_issues

    thinking, first_risk = False, ""
    if think_second_look and answer is not None and answer["risk"] == "unsure":
        second, second_issues = ask(True, think_max_tokens)
        if second is not None and second["risk"] in RISKS and not second_issues:
            thinking, first_risk = True, answer["risk"]
            answer, issues = second, second_issues

    if answer is None:
        return Verdict(
            "unsure",
            "The AI could not give a valid answer for this customer.",
            [],
            "Not assessed by the AI.",
            "Review the facts on this page by hand.",
            issues,
            "ai_failed",
            retries,
            **stats,
        )
    if answer["risk"] not in RISKS:
        answer["risk"] = "unsure"
    return Verdict(
        **answer,
        check_note=issues,
        status="checks_failed" if issues else "ok",
        retries=retries,
        thinking_used=thinking,
        first_risk=first_risk,
        **stats,
    )
