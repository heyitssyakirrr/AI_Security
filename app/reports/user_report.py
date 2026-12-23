"""The user report: one HTML page per chosen user (like ODD's account report). No internet or script needed."""

from __future__ import annotations

from datetime import datetime

from app import cards
from app.cards import UserFacts, country_name, hhmm
from app.facts import REASON_TEXT
from app.reports.style import AMBER, BASE_CSS, COUNTRY_COLOURS, RISK, TITLE, e, n

CSS = (
    BASE_CSS
    + """
.verdict { margin-top: 18px; background: #fff; border: 1px solid #e3e5e9; border-left: 6px solid var(--c); border-radius: 10px;
  overflow: hidden; }
.verdict .top { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 18px; padding: 16px 20px; background: var(--t); }
.verdict .lbl { font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: .5px; color: #4b5059; }
.verdict .level { font-size: 22px; font-weight: 800; color: var(--c); letter-spacing: .5px; }
.verdict .review { margin-left: auto; font-size: 13px; font-weight: 700; color: #fff; background: var(--c); padding: 4px 14px;
  border-radius: 999px; }
.verdict .headline { padding: 14px 20px 4px; font-size: 18px; font-weight: 700; color: #1c1f26; line-height: 1.4; }
.verdict .found { display: grid; grid-template-columns: 190px 1fr; gap: 6px 16px; padding: 10px 20px 16px; font-size: 14.5px;
  color: #1c1f26; }
.verdict .found .k { color: #6b7280; font-size: 13px; font-weight: 600; text-transform: uppercase; letter-spacing: .4px;
  padding-top: 2px; }
.verdict .note { margin: 0 20px 16px; }
.summary { display: grid; grid-template-columns: 3fr 2fr; gap: 14px; }
.col { display: flex; flex-direction: column; gap: 14px; }
.col > .panel:last-child { flex: 1; }
.points { margin: 0; padding: 0; list-style: none; }
.points li { position: relative; padding-left: 22px; margin: 0 0 10px; font-size: 15px; }
.points li::before { content: ""; position: absolute; left: 4px; top: 8px; width: 9px; height: 9px; border-radius: 50%;
  background: var(--c); }
.reason { border-left: 4px solid var(--c); }
.check { border-left: 4px solid #0b57d0; }
.timeline { background: #fff; border: 1px solid #e3e5e9; border-radius: 10px; padding: 14px 18px 10px; }
.trow { display: grid; grid-template-columns: 150px 1fr; align-items: center; gap: 10px; margin: 6px 0; font-size: 13px; }
.track { position: relative; height: 18px; background: #f0f1f2; border-radius: 4px; }
.seg { position: absolute; top: 0; height: 18px; border-radius: 3px; min-width: 3px; }
.axis { display: grid; grid-template-columns: 150px 1fr; gap: 10px; font-size: 11.5px; color: #6b7280; }
.ticks { position: relative; height: 16px; }
.ticks span { position: absolute; transform: translateX(-50%); }
.facts { font-size: 13.5px; margin: 0; padding-left: 18px; }
.facts li { margin: 3px 0; }
details { margin-top: 12px; }
summary { cursor: pointer; color: #0b57d0; font-size: 13.5px; }
pre.card { white-space: pre-wrap; background: #fff; border: 1px solid #e3e5e9; border-radius: 8px; padding: 12px 14px;
  font-size: 12.5px; color: #3d4148; }
@media (max-width: 860px) { .tiles { grid-template-columns: 1fr 1fr; } .summary { grid-template-columns: 1fr; }
  .verdict .found { grid-template-columns: 1fr; } }
"""
)


def _verdict(v: dict, f: UserFacts) -> str:
    colour, tint, name, pill = RISK.get(v["risk"], RISK["unsure"])
    reasons = "".join(f"<span class='tag reason'>{e(REASON_TEXT[r])}</span>" for r in f.reasons)
    second = ""
    if v.get("thinking_used"):
        second = (
            f"Yes: first answer was {e(v.get('first_risk') or 'unsure')}; a second look with thinking on "
            f"gave {e(v['risk'])}"
        )
    rows = [("Chosen because", reasons), ("Second look", second or "<span class='muted'>Not needed</span>")]
    found = "".join(f"<span class='k'>{k}</span><span>{val}</span>" for k, val in rows)
    note = ""
    if v.get("status") == "ai_failed":
        note = "<div class='note'><b>Not assessed by the AI:</b> " + e("; ".join(v.get("check_note") or [])) + "</div>"
    elif v.get("check_note"):
        note = (
            "<div class='note'><b>Check this against the facts below:</b> " + e("; ".join(v["check_note"])) + "</div>"
        )
    return f"""
<section class="verdict" style="--c:{colour};--t:{tint}">
  <div class="top"><span class="lbl">Account risk</span><span class="level">{name}</span>
    <span class="review">{pill}</span></div>
  <div class="headline">{e(v["summary"])}</div>
  <div class="found">{found}</div>{note}
</section>"""


def _summary(v: dict) -> str:
    colour = RISK.get(v["risk"], RISK["unsure"])[0]
    points = "".join(f"<li>{e(p)}</li>" for p in v.get("evidence") or []) or "<li class='muted'>None given.</li>"
    title = {
        "high risk": "Why it is not a traveller or a VPN",
        "low risk": "Why it is not someone else",
        "unsure": "What is missing to decide",
    }.get(v["risk"], "Why")
    return f"""<h2>AI insight</h2>
<section class="summary" style="--c:{colour}">
  <div class="col"><div class="panel"><h3>Evidence</h3><ul class="points">{points}</ul></div></div>
  <div class="col"><div class="panel reason"><h3>{title}</h3>{e(v["why_not_the_other"])}</div>
    <div class="panel check"><h3>Suggested check</h3>{e(v["suggested_check"])}</div></div>
</section>"""


def _tiles(f: UserFacts) -> str:
    fast = f.fastest
    if fast is None:
        fast_num, fast_sub = "-", "no change of country"
    else:
        fast_num = f"{fast['gap_min']} min"
        fast_sub = (
            f"{country_name(fast['from'])} to {country_name(fast['to'])}, {n(fast['km'])} km; "
            f"travel needs {fast['need_min']} min"
        )
    countries = f.country_events
    tiles = [
        ("#3d4148", n(f.events), "Events", "in the window"),
        ("#0b57d0", n(f.ip_count), "IP addresses", f"most new in one hour: {f.max_new_ips_in_hour}"),
        (AMBER, n(len(countries)), "Countries", ", ".join(country_name(c) for c in f.countries[:3])),
        (
            "#b3261e" if fast and fast["too_fast"] else "#1c7a4d",
            fast_num,
            "Tightest change of country",
            fast_sub,
        ),
    ]
    return (
        "<section class='tiles'>"
        + "".join(
            f"<div class='tile' style='border-top-color:{c}'><div class='num'>{e(num)}</div><div class='lbl'>{lbl}</div>"
            f"<div class='sub'>{e(sub)}</div></div>"
            for c, num, lbl, sub in tiles
        )
        + "</section>"
    )


def _timeline(f: UserFacts, start: datetime, end: datetime) -> str:
    span = max((end - start).total_seconds(), 60)
    colours = {c: COUNTRY_COLOURS[i % len(COUNTRY_COLOURS)] for i, c in enumerate(f.countries)}
    rows = []
    for code in f.countries:
        segs = []
        for s in (s for s in f.stretches if s["country"] == code):
            left = (s["start_t"] - start).total_seconds() / span * 100
            width = max((s["end_t"] - s["start_t"]).total_seconds() / span * 100, 0.3)
            segs.append(
                f"<span class='seg' title='{e(hhmm(s['start_t']))} to {e(hhmm(s['end_t']))}, "
                f"{s['events']} events' style='left:{left:.2f}%;width:{width:.2f}%;"
                f"background:{colours[code]}'></span>"
            )
        rows.append(
            f"<div class='trow'><span><b>{e(country_name(code))}</b></span>"
            f"<div class='track'>{''.join(segs)}</div></div>"
        )
    hours = int(span // 3600)
    ticks = "".join(
        f"<span style='left:{h * 3600 / span * 100:.2f}%'>{(start.hour + h) % 24:02d}:00</span>"
        for h in range(0, hours + 1, 2)
    )
    axis = f"<div class='axis'><span></span><div class='ticks'>{ticks}</div></div>"
    return f"<h2>Where the account was used</h2><div class='timeline'>{''.join(rows)}{axis}</div>"


def _ip_table(f: UserFacts, home: str) -> str:
    head = (
        "<tr><th class='l'>IP address</th><th class='l'>Country / city</th><th class='l'>Owner</th>"
        "<th class='l'>Tags</th><th>First</th><th>Last</th><th>Events</th><th>Other customers</th>"
        "<th>Of them briefly</th></tr>"
    )
    body = []
    for ip in f.ips:
        tags = []
        if ip["cloud"]:
            tags.append(f"<span class='tag cloud'>{e(ip['cloud'])}</span>")
        elif cards.is_hosting(ip):
            tags.append("<span class='tag shared'>hosting / VPN company</span>")
        if ip["tor"]:
            tags.append("<span class='tag tor'>Tor exit</span>")
        if (ip["country"] or "??") != home:
            tags.append("<span class='tag foreign'>outside Malaysia</span>")
        unusual = bool(tags)
        place = country_name(ip["country"]) + (f" / {ip['city']}" if ip["city"] else "")
        owner = (ip["owner"] or "unknown") + (f" (AS{ip['asn']})" if ip["asn"] else "")
        body.append(
            f"<tr{' class=hit' if unusual else ''}><td class='l mono'>{e(ip['ip'])}</td><td class='l'>{e(place)}</td>"
            f"<td class='l wrap'>{e(owner)}</td><td class='l'>{''.join(tags) or '<span class=muted>-</span>'}</td>"
            f"<td>{hhmm(ip['first_t'])}</td><td>{hhmm(ip['last_t'])}</td><td>{n(int(ip['events']))}</td>"
            f"<td>{n(int(ip['other_users']))}</td><td>{n(int(ip['other_brief_users']))}</td></tr>"
        )
    style = "--h:#7a5500;--ht:#fdf6e3;--hb:#c9a227"
    return (
        f"<h2>IP addresses ({len(f.ips)})</h2><div class='tbl'><table style='{style}'><thead>{head}</thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def _stretch_table(f: UserFacts) -> str:
    head = (
        "<tr><th class='l'>Country</th><th>From</th><th>To</th><th>Events</th><th>IPs</th>"
        "<th class='l'>Then</th><th>Minutes later</th><th>Km</th><th>Travel needs (min)</th></tr>"
    )
    body = []
    for s in f.stretches[:60]:
        gap = int(round(s["gap_min"])) if s["gap_min"] is not None else None
        need = cards.travel_minutes(s["km"]) if s["km"] is not None else None
        fast = bool(s["next_country"]) and need is not None and gap is not None and gap < need
        body.append(
            f"<tr{' class=hit' if fast else ''}><td class='l'>{e(country_name(s['country']))}</td>"
            f"<td>{hhmm(s['start_t'])}</td><td>{hhmm(s['end_t'])}</td><td>{n(int(s['events']))}</td><td>{s['ips']}</td>"
            f"<td class='l'>{e(country_name(s['next_country'])) if s['next_country'] else '-'}</td>"
            f"<td>{'-' if gap is None else gap}</td><td>{'-' if s['km'] is None else n(int(s['km']))}</td>"
            f"<td>{'-' if need is None or not s['next_country'] else n(need)}{' &middot; too fast' if fast else ''}</td></tr>"
        )
    more = (
        f"<p class='muted'>Showing the first 60 of {len(f.stretches)} stretches.</p>" if len(f.stretches) > 60 else ""
    )
    style = "--h:#3d4148;--ht:#f0f1f2;--hb:#c3c7cc"
    return (
        f"<h2>Country timeline ({f.changes} changes)</h2><div class='tbl'><table style='{style}'><thead>{head}</thead>"
        f"<tbody>{''.join(body)}</tbody></table></div>{more}"
    )


def render_user_report(
    f: UserFacts,
    v: dict,
    card: str,
    window: tuple[datetime, datetime],
    window_name: str,
    home: str,
    model: str,
    prompt_version: str,
    ip_db: dict,
    brief_rows: int = 3,
    shared_min: int = 20,
) -> str:
    start, end = window
    generated = datetime.now()
    checks = "".join(f"<li>{e(line.removeprefix('- '))}</li>" for line in cards.checks(f, home, brief_rows, shared_min))
    took = (
        f"{v.get('calls', 0)} AI calls, {v.get('seconds', 0):.1f} s, {v.get('prompt_tokens', 0)} prompt and "
        f"{v.get('completion_tokens', 0)} answer tokens, {v.get('retries', 0)} retries"
    )
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE} &middot; {e(f.user_id)}</title>
<style>{CSS}</style>
</head>
<body>
<header>
  <h1>{TITLE} &middot; Customer review</h1>
  <div class="meta"><span>User ID: <b>{e(f.user_id)}</b></span>
    <span>Window: <b>{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M}</b></span>
    <span>Generated: <b>{generated:%d %b %Y, %H:%M}</b></span></div>
</header>
{_verdict(v, f)}
{_summary(v)}
{_tiles(f)}
{_timeline(f, start, end)}
<h2>Checks by code</h2><div class="panel"><ul class="facts">{checks}</ul></div>
{_ip_table(f, home)}
{_stretch_table(f)}
<details><summary>Show the facts the AI read (card)</summary><pre class="card">{e(card)}</pre></details>
<footer>"High risk" means this IP pattern does not fit one real customer; it does not confirm that the account was
taken over. The log has no login result. &middot; Model {e(model)}, prompt {e(prompt_version)}; {e(took)}.
&middot; Window {e(window_name)}. &middot; IP data: DB-IP Lite ({e(ip_db.get("dbip_month", ""))}),
<a href="https://db-ip.com">db-ip.com</a>, CC BY 4.0; AWS and Google Cloud published ranges; Tor Project exit list.</footer>
</body>
</html>"""
