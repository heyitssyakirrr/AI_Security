"""Build one card per chosen account: the facts in short plain text, every number written by code.

The LLM only reads the card, so the card holds everything needed to judge and only facts: no guesses about why
something happened (no "probably a VPN", no "normal"). The account ID is not on the card: the LLM does not need it.
Numbers are written without thousands separators, so the number check compares like with like.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

import duckdb

from app.countries import country_name
from app.facts import REASON_TEXT


@dataclass
class UserFacts:
    """Everything job 1 knows about one chosen account; also what the user report shows."""

    user_id: str
    reasons: list[str]
    priority: int
    events: int
    ip_count: int
    ips: list[dict] = field(default_factory=list)  # one per IP, ordered by first use
    stretches: list[dict] = field(default_factory=list)  # country timeline

    @property
    def countries(self) -> list[str]:
        """Country codes, most events first ("??" for IPs with no known country)."""
        totals = self.country_events
        return sorted(totals, key=lambda c: -totals[c])

    @property
    def country_events(self) -> dict[str, int]:
        totals: dict[str, int] = defaultdict(int)
        for ip in self.ips:
            totals[ip["country"] or "??"] += ip["events"]
        return dict(totals)

    @property
    def changes(self) -> int:
        return max(0, len(self.stretches) - 1)

    @property
    def shortest_gap(self) -> dict | None:
        """The change of country with the fewest minutes between the two countries."""
        moves = [s for s in self.stretches if s.get("next_country") and s.get("gap_min") is not None]
        if not moves:
            return None
        s = min(moves, key=lambda s: s["gap_min"])
        return {"from": s["country"], "to": s["next_country"], "gap_min": int(round(s["gap_min"])), "at": s["end_t"]}

    def flags(self) -> dict[str, int]:
        return {
            "tor": sum(1 for ip in self.ips if ip["tor"]),
            "cloud": sum(1 for ip in self.ips if ip["cloud"]),
            "shared_brief": sum(1 for ip in self.ips if ip["shared_brief"]),
        }


def load_facts(
    con: duckdb.DuckDBPyConnection, chosen_sql: str, ips_sql: str, stretches_sql: str
) -> dict[str, UserFacts]:
    """Read job 1's three tables (as SQL sources) into UserFacts, keyed by account ID."""
    users: dict[str, UserFacts] = {}
    for user_id, reasons, priority, events, ips in con.execute(
        f"SELECT user_id, reasons, priority, events, ips FROM {chosen_sql}"
    ).fetchall():
        users[user_id] = UserFacts(user_id, list(reasons), int(priority), int(events), int(ips))
    cols = [
        "user_id",
        "ip",
        "events",
        "first_t",
        "last_t",
        "country",
        "asn",
        "owner",
        "cloud",
        "tor",
        "other_users",
        "other_brief_users",
        "brief_first",
        "brief_last",
        "shared_brief",
    ]
    for row in con.execute(f"SELECT {', '.join(cols)} FROM {ips_sql} ORDER BY user_id, first_t, ip").fetchall():
        rec = dict(zip(cols, row, strict=True))
        if rec["user_id"] in users:
            users[rec["user_id"]].ips.append(rec)
    cols = ["user_id", "run", "country", "start_t", "end_t", "events", "ips", "next_country", "gap_min"]
    for row in con.execute(f"SELECT {', '.join(cols)} FROM {stretches_sql} ORDER BY user_id, run").fetchall():
        rec = dict(zip(cols, row, strict=True))
        if rec["user_id"] in users:
            users[rec["user_id"]].stretches.append(rec)
    return users


def hhmm(t: datetime) -> str:
    return t.strftime("%H:%M")


def owner_text(ip: dict) -> str:
    if not ip["owner"]:
        return "owner unknown"
    return ip["owner"] + (f" (AS{ip['asn']})" if ip["asn"] else "")


def ip_flags(ip: dict) -> list[str]:
    """The published-list and shared-IP flags of one IP, as short facts."""
    out = []
    if ip["tor"]:
        out.append("on the Tor exit list")
    if ip["cloud"]:
        out.append(f"in a published cloud range ({ip['cloud']})")
    if ip["shared_brief"]:
        out.append("flagged: used briefly by many accounts")
    return out


def sharing_text(ip: dict, brief_rows: int) -> str:
    """How many other accounts used the IP; for a flagged IP also when the brief accounts were seen."""
    others = int(ip["other_users"])
    text = f"other accounts on this IP: {others}"
    brief = int(ip["other_brief_users"])
    if others and brief:
        text += f", {brief} of them with {brief_rows} events or fewer"
    if ip["shared_brief"] and ip["brief_first"] and ip["brief_last"]:
        text += f", seen between {hhmm(ip['brief_first'])} and {hhmm(ip['brief_last'])}"
    return text


def reason_text(reason: str, home: str) -> str:
    return REASON_TEXT[reason].replace("the home country", country_name(home))


def _ip_order(ip: dict, home: str) -> tuple:
    """IPs with a flag or outside the home country first, then by events: the card keeps the most useful ones."""
    unusual = bool(ip["cloud"]) or bool(ip["tor"]) or bool(ip["shared_brief"]) or (ip["country"] or "??") != home
    return (not unusual, -int(ip["events"]))


def build_card(
    f: UserFacts,
    window: tuple[datetime, datetime],
    home: str,
    brief_rows: int,
    max_ips: int,
    max_stretches: int,
) -> str:
    start, end = window
    countries = f.country_events
    lines = [
        f"Account activity, {start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M} (log time; times below are HH:MM).",
        f"The bank's home country: {country_name(home)}.",
        f"Events: {f.events} from {f.ip_count} {'IP' if f.ip_count == 1 else 'IPs'} in {len(countries)} "
        f"{'country' if len(countries) == 1 else 'countries'}: "
        + ", ".join(f"{country_name(c)} {countries[c]}" for c in f.countries)
        + ".",
        "Selected because: " + "; ".join(reason_text(r, home) for r in f.reasons) + ".",
        "",
        "IPs, in order of first use:",
    ]
    keep = sorted(f.ips, key=lambda ip: _ip_order(ip, home))[:max_ips]
    kept = {id(ip) for ip in keep}
    for n, ip in enumerate((ip for ip in f.ips if id(ip) in kept), start=1):
        parts = [
            country_name(ip["country"]),
            owner_text(ip),
            f"{hhmm(ip['first_t'])} to {hhmm(ip['last_t'])}",
            f"{ip['events']} {'event' if ip['events'] == 1 else 'events'}",
            sharing_text(ip, brief_rows),
            *ip_flags(ip),
        ]
        lines.append(f"{n}. " + "; ".join(parts))
    left = [ip for ip in f.ips if id(ip) not in kept]
    if left:
        by_country: dict[str, list[int]] = {}
        for ip in left:
            by_country.setdefault(country_name(ip["country"]), []).append(int(ip["events"]))
        parts = [f"{len(v)} in {name} with {sum(v)} events" for name, v in by_country.items()]
        lines.append(f"- and {len(left)} more IPs not listed: " + "; ".join(parts))

    lines += ["", f"Country sequence ({f.changes} {'change' if f.changes == 1 else 'changes'} of country):"]
    for i, s in enumerate(f.stretches[:max_stretches]):
        line = (
            f"- {country_name(s['country'])} {hhmm(s['start_t'])} to {hhmm(s['end_t'])}, {s['events']} "
            f"{'event' if s['events'] == 1 else 'events'} on {s['ips']} {'IP' if s['ips'] == 1 else 'IPs'}"
        )
        if i > 0:
            gap = int(round(f.stretches[i - 1]["gap_min"]))
            line += f" ({gap} min after the previous country)"
        lines.append(line)
    if len(f.stretches) > max_stretches:
        rest = f.stretches[max_stretches:]
        lines.append(
            f"- ... {len(rest)} more stretches, the last ending {hhmm(rest[-1]['end_t'])} in "
            f"{country_name(rest[-1]['country'])}"
        )
    flags = f.flags()
    lines += [
        "",
        f"Flags: Tor exit IPs: {flags['tor']}; published cloud IPs: {flags['cloud']}; "
        f"IPs used briefly by many accounts: {flags['shared_brief']}",
    ]
    return "\n".join(lines)
