"""Build one card per chosen user: the facts in short plain text, every number written by code.

The LLM only reads the card, so the card must hold everything needed to judge, and nothing it should not repeat.
Numbers are written without thousands separators, so the number check compares like with like.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

import duckdb

from app.facts import REASON_TEXT

COUNTRY_NAMES = {
    "MY": "Malaysia",
    "SG": "Singapore",
    "TH": "Thailand",
    "ID": "Indonesia",
    "BN": "Brunei",
    "PH": "Philippines",
    "VN": "Vietnam",
    "KH": "Cambodia",
    "LA": "Laos",
    "MM": "Myanmar",
    "CN": "China",
    "HK": "Hong Kong",
    "TW": "Taiwan",
    "JP": "Japan",
    "KR": "South Korea",
    "IN": "India",
    "BD": "Bangladesh",
    "PK": "Pakistan",
    "LK": "Sri Lanka",
    "NP": "Nepal",
    "AU": "Australia",
    "NZ": "New Zealand",
    "SA": "Saudi Arabia",
    "AE": "United Arab Emirates",
    "QA": "Qatar",
    "KW": "Kuwait",
    "OM": "Oman",
    "BH": "Bahrain",
    "JO": "Jordan",
    "EG": "Egypt",
    "TR": "Turkey",
    "IR": "Iran",
    "IQ": "Iraq",
    "IL": "Israel",
    "GB": "United Kingdom",
    "IE": "Ireland",
    "FR": "France",
    "DE": "Germany",
    "NL": "Netherlands",
    "BE": "Belgium",
    "LU": "Luxembourg",
    "CH": "Switzerland",
    "AT": "Austria",
    "IT": "Italy",
    "ES": "Spain",
    "PT": "Portugal",
    "SE": "Sweden",
    "NO": "Norway",
    "DK": "Denmark",
    "FI": "Finland",
    "IS": "Iceland",
    "PL": "Poland",
    "CZ": "Czechia",
    "RO": "Romania",
    "BG": "Bulgaria",
    "HU": "Hungary",
    "UA": "Ukraine",
    "RU": "Russia",
    "MD": "Moldova",
    "LT": "Lithuania",
    "LV": "Latvia",
    "EE": "Estonia",
    "RS": "Serbia",
    "GR": "Greece",
    "CY": "Cyprus",
    "US": "United States",
    "CA": "Canada",
    "MX": "Mexico",
    "BR": "Brazil",
    "AR": "Argentina",
    "CL": "Chile",
    "CO": "Colombia",
    "PE": "Peru",
    "ZA": "South Africa",
    "NG": "Nigeria",
    "KE": "Kenya",
    "MA": "Morocco",
    "SC": "Seychelles",
    "PA": "Panama",
    "VG": "British Virgin Islands",
}


def country_name(code: str | None) -> str:
    if not code or code == "??":
        return "unknown country"
    return COUNTRY_NAMES.get(code, code)


@dataclass
class UserFacts:
    """Everything job 1 knows about one chosen user; also what the user report shows."""

    user_id: str
    reasons: list[str]
    priority: int
    events: int
    ip_count: int
    max_new_ips_in_hour: int
    ips: list[dict] = field(default_factory=list)  # one per IP, ordered by first use
    stretches: list[dict] = field(default_factory=list)  # country timeline

    @property
    def countries(self) -> list[str]:
        seen: dict[str, int] = {}
        for ip in self.ips:
            code = ip["country"] or "??"
            seen[code] = seen.get(code, 0) + ip["events"]
        return sorted(seen, key=lambda c: -seen[c])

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
    def returns(self) -> int:
        """Times the account went back to the country it was in just before (A -> B -> A)."""
        c = [s["country"] for s in self.stretches]
        return sum(1 for i in range(2, len(c)) if c[i] == c[i - 2])

    @property
    def fastest(self) -> dict | None:
        """The tightest change of country: the least time compared with the travel time it needs."""
        best = None
        for s in self.stretches:
            if s.get("km") is None or s.get("gap_min") is None or not s.get("next_country"):
                continue
            gap = int(round(s["gap_min"]))  # the same rounding as the timeline lines
            need = travel_minutes(s["km"])
            ratio = (gap + 0.5) / (need + 0.5)
            if best is None or ratio < best["ratio"]:
                best = {
                    "ratio": ratio,
                    "km": int(s["km"]),
                    "gap_min": gap,
                    "need_min": need,
                    "too_fast": gap < need,
                    "from": s["country"],
                    "to": s["next_country"],
                    "at": s["end_t"],
                }
        return best


def load_facts(
    con: duckdb.DuckDBPyConnection, chosen_sql: str, ips_sql: str, stretches_sql: str
) -> dict[str, UserFacts]:
    """Read job 1's three tables (as SQL sources) into UserFacts, keyed by user ID."""
    users: dict[str, UserFacts] = {}
    for user_id, reasons, priority, events, ips, max_new in con.execute(
        f"SELECT user_id, reasons, priority, events, ips, max_new_ips_in_hour FROM {chosen_sql}"
    ).fetchall():
        users[user_id] = UserFacts(user_id, list(reasons), int(priority), int(events), int(ips), int(max_new))
    cols = [
        "user_id",
        "ip",
        "events",
        "first_t",
        "last_t",
        "country",
        "region",
        "city",
        "lat",
        "lon",
        "asn",
        "owner",
        "cloud",
        "tor",
        "other_users",
        "other_brief_users",
        "shared_brief",
    ]
    for row in con.execute(f"SELECT {', '.join(cols)} FROM {ips_sql} ORDER BY user_id, first_t, ip").fetchall():
        rec = dict(zip(cols, row, strict=True))
        if rec["user_id"] in users:
            users[rec["user_id"]].ips.append(rec)
    cols = [
        "user_id",
        "run",
        "country",
        "start_t",
        "end_t",
        "events",
        "ips",
        "next_country",
        "last_ip",
        "next_first_ip",
        "gap_min",
        "km",
    ]
    for row in con.execute(f"SELECT {', '.join(cols)} FROM {stretches_sql} ORDER BY user_id, run").fetchall():
        rec = dict(zip(cols, row, strict=True))
        if rec["user_id"] in users:
            users[rec["user_id"]].stretches.append(rec)
    return users


def hhmm(t: datetime) -> str:
    return t.strftime("%H:%M")


def _owner(ip: dict) -> str:
    if not ip["owner"]:
        return "owner unknown"
    return f'owner "{ip["owner"]}"' + (f" (AS{ip['asn']})" if ip["asn"] else "")


def _place(ip: dict) -> str:
    name = country_name(ip["country"])
    return f"{name} ({ip['city']})" if ip["city"] else name


MOBILE_OWNERS: tuple[str, ...] = ()
HOSTING_OWNERS: tuple[str, ...] = ()


def configure(mobile_owners: tuple[str, ...], hosting_owners: tuple[str, ...]) -> None:
    """Set the editable owner lists (IPW_HOME_MOBILE_OWNERS, IPW_HOSTING_OWNERS)."""
    global MOBILE_OWNERS, HOSTING_OWNERS
    MOBILE_OWNERS, HOSTING_OWNERS = mobile_owners, hosting_owners


def _word(word: str, text: str) -> bool:
    """`word` as a whole word (or words) in `text`: 'digi' matches 'DiGi Telecommunications', not 'DigitalOcean'."""
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def is_hosting(ip: dict) -> bool:
    owner = (ip.get("owner") or "").lower()
    return bool(ip.get("cloud")) or any(_word(w, owner) for w in HOSTING_OWNERS)


def is_home_mobile(ip: dict, home: str) -> bool:
    owner = (ip.get("owner") or "").lower()
    return (ip.get("country") or "") == home and any(_word(w, owner) for w in MOBILE_OWNERS)


def _tags(ip: dict) -> str:
    tags = []
    if is_hosting(ip):
        tags.append("hosting or VPN company")
    if ip["cloud"]:
        tags.append(f"published cloud range: {ip['cloud']}")
    if ip["tor"]:
        tags.append("on the Tor exit list")
    return "; " + "; ".join(tags) if tags else ""


def _sharing(ip: dict, brief_rows: int) -> str:
    others = int(ip["other_users"])
    if others == 0:
        return "no other customers on this IP"
    brief = int(ip["other_brief_users"])
    text = f"{others} other customers on this IP"
    if brief:
        text += f", {brief} of them with only {brief_rows} events or fewer"
    if ip.get("shared_brief"):
        return text + " (the credential-stuffing pattern)"
    return text + " (normal: phone and home networks share IPs)"


def _ip_order(ip: dict, home: str) -> tuple:
    """Unusual IPs first (cloud, Tor, foreign, shared), then by events: the card keeps the most useful ones."""
    unusual = bool(ip["cloud"]) or bool(ip["tor"]) or (ip["country"] or "??") != home
    return (not unusual, -int(ip["events"]))


def build_card(
    f: UserFacts,
    window: tuple[datetime, datetime],
    home: str,
    brief_rows: int,
    max_ips: int,
    max_stretches: int,
    shared_min: int = 20,
) -> str:
    start, end = window
    countries = f.country_events
    by_ip = {ip["ip"]: ip for ip in f.ips}
    lines = [
        f"Customer {f.user_id}.",
        f"Window: {start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M} (Malaysia time; times below are HH:MM in this "
        "window).",
        f"Activity: {f.events} events from {f.ip_count} IPs in {len(countries)} "
        f"{'country' if len(countries) == 1 else 'countries'}: "
        + ", ".join(f"{country_name(c)} {countries[c]} events" for c in f.countries)
        + ".",
        "Chosen because: " + "; ".join(REASON_TEXT[r] for r in f.reasons) + ".",
        "",
        "IPs (in order of first use):",
    ]
    keep = sorted(f.ips, key=lambda ip: _ip_order(ip, home))[:max_ips]
    kept = {id(ip) for ip in keep}
    for n, ip in enumerate((ip for ip in f.ips if id(ip) in kept), start=1):
        lines.append(
            f"- IP{n}: {_place(ip)}, {_owner(ip)}{_tags(ip)}; used {hhmm(ip['first_t'])} to "
            f"{hhmm(ip['last_t'])}; {ip['events']} events; {_sharing(ip, brief_rows)}"
        )
    left = [ip for ip in f.ips if id(ip) not in kept]
    if left:
        by_country: dict[str, list[int]] = {}
        for ip in left:
            by_country.setdefault(country_name(ip["country"]), []).append(int(ip["events"]))
        parts = [f"{len(v)} in {name} with {sum(v)} events" for name, v in by_country.items()]
        lines.append(f"- and {len(left)} more IPs not listed: " + "; ".join(parts))
    if f.max_new_ips_in_hour > 1:
        lines.append(f"Most new IPs first used within one clock hour: {f.max_new_ips_in_hour}.")

    lines += [
        "",
        f"Country timeline ({f.changes} {'change' if f.changes == 1 else 'changes'} of country"
        + (f"; went back to the previous country {f.returns} times" if f.returns else "")
        + "):",
    ]
    for s in f.stretches[:max_stretches]:
        line = (
            f"- {country_name(s['country'])} {hhmm(s['start_t'])} to {hhmm(s['end_t'])}, {s['events']} events"
            f" on {s['ips']} {'IP' if s['ips'] == 1 else 'IPs'}"
        )
        if s["next_country"]:
            gap = int(round(s["gap_min"]))
            line += f" -> then {country_name(s['next_country'])} {gap} min later"
            if s["km"] is not None:
                line += f", {int(s['km'])} km away"
                need = travel_minutes(s["km"])
                if gap < need:
                    why = explained(s, by_ip, home)
                    line += f" (travel needs at least {need} min; " + (f"too fast, but {why})" if why else "TOO FAST)")
                else:
                    line += f" (travel needs at least {need} min)"
        lines.append(line)
    if len(f.stretches) > max_stretches:
        rest = f.stretches[max_stretches:]
        lines.append(
            f"- ... {len(rest)} more stretches, the last ending {hhmm(rest[-1]['end_t'])} in "
            f"{country_name(rest[-1]['country'])}"
        )
    if f.changes > 3:
        pairs: dict[tuple[str, ...], int] = {}
        for s in f.stretches:
            if s["next_country"]:
                key = tuple(sorted((country_name(s["country"]), country_name(s["next_country"]))))
                pairs[key] = pairs.get(key, 0) + 1
        top = sorted(pairs.items(), key=lambda kv: -kv[1])[:4]
        lines.append("Switches between countries: " + "; ".join(f"{a} and {b} {n} times" for (a, b), n in top) + ".")
    lines += ["", "Checks by code:"] + checks(f, home, brief_rows, shared_min)
    fast = f.fastest
    if fast:
        lines.append(
            f"Tightest change: {country_name(fast['from'])} to {country_name(fast['to'])}, {fast['km']} km in "
            f"{fast['gap_min']} min; travel needs at least {fast['need_min']} min."
        )
    return "\n".join(lines)


CAR_KMH, PLANE_KMH, AIRPORT_MIN = 100, 900, 120


def travel_minutes(km: float) -> int:
    """The least time one person needs to cover `km`: by road (about 100 km/h) or by plane (900 km/h plus about
    2 hours at airports), whichever is faster. KL to Singapore (300 km): 140 min; Johor Bahru to Singapore: minutes."""
    return int(min(km / CAR_KMH * 60, km / PLANE_KMH * 60 + AIRPORT_MIN))


def too_fast(s: dict) -> bool:
    return int(round(s["gap_min"])) < travel_minutes(s["km"])


def explained(s: dict, by_ip: dict, home: str) -> str | None:
    """Why a too-fast change of country can still be one person: a roaming Malaysian phone or a VPN switch."""
    sides = [by_ip.get(s.get("last_ip")), by_ip.get(s.get("next_first_ip"))]
    if any(ip is not None and is_home_mobile(ip, home) for ip in sides):
        return "a roaming Malaysian phone can do this"
    if any(ip is not None and is_hosting(ip) for ip in sides):
        return "a VPN switch can do this"
    return None


def checks(f: UserFacts, home: str, brief_rows: int, shared_min: int = 20) -> list[str]:
    """Plain counts that a small model should not have to work out itself. Facts, not verdicts."""
    by_ip = {ip["ip"]: ip for ip in f.ips}
    moves = [s for s in f.stretches if s["next_country"] and s["km"] is not None and s["gap_min"] is not None]

    fast = [s for s in moves if too_fast(s)]
    unexplained = [s for s in fast if explained(s, by_ip, home) is None]
    hosting = [ip for ip in f.ips if is_hosting(ip)]
    tor = [ip for ip in f.ips if ip["tor"]]
    shared = [ip for ip in f.ips if ip.get("shared_brief")]  # the same rule job 1 used to choose
    out = [
        f"- Country changes too fast for travel: {len(fast)} of {len(moves)}; NOT explained by a roaming Malaysian "
        f"phone or a VPN switch: {len(unexplained)}",
        f"- IPs of a hosting or VPN company: {len(hosting)}; IPs on the Tor exit list: {len(tor)}",
        f"- IPs this customer used briefly that many other customers also used briefly ({shared_min} or more, most of "
        f"that IP's users): {len(shared)}",
    ]
    owners = sorted({ip["owner"] for ip in f.ips if (ip["country"] or "??") != home and ip["owner"]})
    if owners:
        out.append(f"- Network owners outside {country_name(home)}: " + "; ".join(owners[:6]))
    return out
