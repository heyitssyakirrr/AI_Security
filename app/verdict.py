"""Job 2's AI step for one account: prompt, JSON answer, code checks, one retry.

The AI decides; code only checks the answer before it is saved:
  - the JSON parses, every field is filled, `risk` and `pattern` are allowed values
  - `pattern` and `risk` agree (travel or roaming -> low risk; possible unauthorised access -> high risk)
  - every number and time in summary / reason / evidence also appears in the card
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from app.llm_client import LlmClient, LlmError

PROMPT_VERSION = "ipw-2026-12-24.2"
RISKS = ["high risk", "low risk"]
PATTERNS = ["travel", "roaming", "VPN or proxy", "possible unauthorised access"]
# The risk a pattern must have; "VPN or proxy" can be either, the AI decides.
PATTERN_RISK = {"travel": "low risk", "roaming": "low risk", "possible unauthorised access": "high risk"}
AVOID = ["hacker", "attacker", "criminal", "fraudster"]

SYSTEM = """You help a bank analyst decide whether a mobile-banking account may have been used by someone other than
the customer. You get the facts about one account for one night, worked out by code from the bank's log and from
published IP lists. Judge only these facts. Do not assume anything the facts do not say.

What the facts mean:
- Country and network owner come from an IP database. They describe the network, not the person.
- "Other accounts on this IP": how many other customers used the same IP. Many accounts on one IP is normal:
  mobile networks and homes share IPs.
- "Flagged: used briefly by many accounts": many accounts each touched that IP for only a few events. Automated
  login tools trying many accounts leave this trace.
- "On the Tor exit list": the connection came through the Tor anonymity network.
- "In a published cloud range": the connection came from a cloud provider's servers, not a phone or home network.
- "N min after the previous country": minutes between the last event in one country and the first in the next.
  The facts give no distances: judge from the country names whether one person could travel between them in
  that many minutes.

Step 1, choose the pattern that fits the facts best:
- "travel": the account moved between countries with enough time to travel, or stayed in one foreign country;
- "roaming": a phone abroad that also appears on a home-country mobile network;
- "VPN or proxy": IPs of companies that run servers, VPNs or proxies;
- "possible unauthorised access": the facts fit someone other than the customer better, for example a flagged IP,
  a Tor or cloud IP, or countries too far apart for the minutes between them.

Step 2, decide the risk:
- "high risk" for "possible unauthorised access";
- "low risk" for "travel" or "roaming";
- for "VPN or proxy": "high risk" if a flag or a too-short time between far-apart countries is present, else "low risk".

Write plainly and professionally. Do not accuse the customer. Do not use words such as "hacker" or "attacker".
Copy every number and time exactly as written in the facts; do not calculate new ones, and do not write
distances or travel times (they are not in the facts).

Answer in JSON:
- evidence: 2 or 3 short facts from the card that decide it, each with its numbers or times
- reason: one sentence, why this pattern fits better than the others
- pattern: "travel", "roaming", "VPN or proxy" or "possible unauthorised access"
- risk: "high risk" or "low risk"
- summary: one sentence, what happened on the account"""

SCHEMA = {
    "type": "object",
    "properties": {
        "evidence": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 3},
        "reason": {"type": "string"},
        "pattern": {"type": "string", "enum": PATTERNS},
        "risk": {"type": "string", "enum": RISKS},
        "summary": {"type": "string"},
    },
    "required": ["evidence", "reason", "pattern", "risk", "summary"],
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
    pattern = str(out.get("pattern", "")).strip()
    out["pattern"] = next((p for p in PATTERNS if p.lower() == pattern.lower()), pattern)
    evidence = out.get("evidence")
    if isinstance(evidence, str):
        evidence = [e.strip(" -•") for e in re.split(r"\n|; ", evidence) if e.strip(" -•")]
    out["evidence"] = [str(e).strip() for e in (evidence or []) if str(e).strip()][:3]
    for key in ("summary", "reason"):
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
    for key in ("summary", "reason"):
        if not answer[key]:
            issues.append(f"{key} is empty")
    if len(answer["evidence"]) < 2:
        issues.append("evidence needs 2 or 3 facts")
    text = " ".join([answer["summary"], answer["reason"], *answer["evidence"]])
    unknown = sorted(numbers(text) - numbers(card) - {"0", "1", "2"})
    if unknown:
        issues.append("these numbers or times are not in the facts: " + ", ".join(unknown))
    words = [w for w in AVOID if re.search(rf"\b{w}s?\b", text, re.IGNORECASE)]
    if words:
        issues.append("do not use the words " + ", ".join(words))
    return issues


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
    return Verdict(
        **answer,
        check_note=issues,
        status="checks_failed" if issues else "ok",
        retries=retries,
        **stats,
    )
