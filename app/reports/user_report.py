"""The user report: one HTML page per chosen account. No internet or script needed.

Top: the AI's answer in one card. Below: the facts the AI was given (code), so an analyst can check the answer.
"""

from __future__ import annotations

from datetime import datetime

from app.cards import UserFacts, hhmm, ip_flags, owner_text, reason_text
from app.countries import country_name
from app.reports.style import BASE_CSS, COUNTRY_COLOURS, RISK, TITLE, e, n

CSS = (
    BASE_CSS
    + """
.answer { margin-top: 18px; background: #fff; border: 1px solid #e3e5e9; border-left: 6px solid var(--c);
  border-radius: 10px; padding: 16px 20px; }
.answer .top { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px; }
.answer .level { font-size: 20px; font-weight: 800; color: var(--c); letter-spacing: .5px; }
.answer .pill { font-size: 12.5px; font-weight: 700; color: #fff; background: var(--c); padding: 3px 12px;
  border-radius: 999px; }
.answer .pattern { font-size: 13px; color: #1c1f26; background: #f0f1f2; padding: 3px 10px; border-radius: 999px; }
.answer .pattern small { color: #6b7280; font-weight: 600; text-transform: uppercase; letter-spacing: .4px;
  margin-right: 4px; }
.answer .headline { margin: 10px 0 6px; font-size: 17px; font-weight: 700; color: #1c1f26; line-height: 1.4; }
.answer ul { margin: 6px 0 8px; padding-left: 20px; font-size: 14.5px; color: #1c1f26; }
.answer li { margin: 2px 0; }
.answer .reason { font-size: 14px; color: #3d4148; }
.answer .reason b { color: #1c1f26; }
.answer .meta2 { margin-top: 10px; font-size: 12.5px; color: #6b7280; }
.answer .note { margin: 10px 0 0; }
.timeline { background: #fff; border: 1px solid #e3e5e9; border-radius: 10px; padding: 14px 18px 10px; }
.trow { display: grid; grid-template-columns: 150px 1fr; align-items: center; gap: 10px; margin: 6px 0; font-size: 13px; }
.track { position: relative; height: 18px; background: #f0f1f2; border-radius: 4px; }
.seg { position: absolute; top: 0; height: 18px; border-radius: 3px; min-width: 3px; }
.axis { display: grid; grid-template-columns: 150px 1fr; gap: 10px; font-size: 11.5px; color: #6b7280; }
.ticks { position: relative; height: 16px; }
.ticks span { position: absolute; transform: translateX(-50%); }
.flags { margin: 0; padding: 0; list-style: none; font-size: 14px; }
.flags li { padding: 4px 0; }
.flags .yes { color: #b3261e; font-weight: 700; }
.flags .no { color: #1c7a4d; }
.ipt td { white-space: normal; }
.ipt td.ip { white-space: nowrap; }
@media (max-width: 860px) { .tiles { grid-template-columns: 1fr 1fr; } }
"""
)


def _answer(v: dict, f: UserFacts, home: str, model: str) -> str:
    colour, _tint, name, pill = RISK.get(v["risk"], RISK["not assessed"])
    selected = "; ".join(reason_text(r, home) for r in f.reasons)
    pattern = f"<span class='pattern'><small>AI assessment</small>{e(v['pattern'])}</span>" if v.get("pattern") else ""
    evidence = "".join(f"<li>{e(p)}</li>" for p in v.get("evidence") or [])
    note = ""
    if v.get("status") == "ai_failed":
        note = "<div class='note'><b>Not assessed by the AI:</b> " + e("; ".join(v.get("check_note") or [])) + "</div>"
    elif v.get("check_note"):
        note = (
            "<div class='note'><b>Check this against the facts below:</b> " + e("; ".join(v["check_note"])) + "</div>"
        )
    reason = f"<div class='reason'><b>Why:</b> {e(v['reason'])}</div>" if v.get("reason") else ""
    return f"""
<section class="answer" style="--c:{colour}">
  <div class="top"><span class="level">{name}</span><span class="pill">{pill}</span>{pattern}</div>
  <div class="headline">{e(v["summary"])}</div>
  {f"<ul>{evidence}</ul>" if evidence else ""}
  {reason}{note}
  <div class="meta2">Selected because: {e(selected)} &middot; The risk, pattern and text above are the AI's
    assessment ({e(model)}); everything below is worked out by code from the log and published IP lists.</div>
</section>"""


def _tiles(f: UserFacts) -> str:
    gap = f.shortest_gap
    if gap is None:
        gap_num, gap_sub = "-", "one country only"
    else:
        gap_num, gap_sub = f"{gap['gap_min']} min", f"{country_name(gap['from'])} to {country_name(gap['to'])}"
    tiles = [
        ("#3d4148", n(f.events), "Events", "in the window"),
        ("#0b57d0", n(f.ip_count), "IP addresses", ""),
        ("#c9a227", n(len(f.countries)), "Countries", ", ".join(country_name(c) for c in f.countries[:3])),
        ("#6d4c9f", gap_num, "Shortest time between countries", gap_sub),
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


def _flags(f: UserFacts, brief_rows: int) -> str:
    flags = f.flags()
    shared = [ip for ip in f.ips if ip["shared_brief"]]
    items = [
        ("Tor exit IPs", flags["tor"], "IPs on the Tor Project's published exit list"),
        ("Published cloud IPs", flags["cloud"], "IPs in AWS or Google Cloud's published ranges"),
        (
            "IPs used briefly by many accounts",
            flags["shared_brief"],
            "; ".join(
                f"{ip['ip']}: {n(int(ip['other_users']) + 1)} accounts, {n(int(ip['other_brief_users']))} others with "
                f"{brief_rows} events or fewer, {hhmm(ip['brief_first'])} to {hhmm(ip['brief_last'])}"
                for ip in shared
            )
            or "many accounts each touching one IP for a few events",
        ),
    ]
    rows = "".join(
        f"<li><span class='{'yes' if v else 'no'}'>{e(label)}: {v}</span> <span class='muted'>&middot; {e(note)}"
        "</span></li>"
        for label, v, note in items
    )
    return f"<h2>Flags found</h2><div class='panel'><ul class='flags'>{rows}</ul></div>"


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
                f"background:{colours.get(code, '#3d4148')}'></span>"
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


def _ip_table(f: UserFacts, home: str, brief_rows: int) -> str:
    head = (
        "<tr><th class='l'>IP address</th><th class='l'>Country</th><th class='l'>Network owner</th>"
        "<th class='l'>Flags</th><th>Used</th><th>Events</th><th>Other accounts</th></tr>"
    )
    body = []
    for ip in f.ips:
        tags = [f"<span class='tag flag'>{e(t)}</span>" for t in ip_flags(ip)]
        foreign = (ip["country"] or "??") != home
        others = n(int(ip["other_users"]))
        if int(ip["other_brief_users"]):
            others += f" <span class='muted'>({n(int(ip['other_brief_users']))} brief)</span>"
        body.append(
            f"<tr{' class=hit' if tags or foreign else ''}><td class='l ip mono'>{e(ip['ip'])}</td>"
            f"<td class='l'>{e(country_name(ip['country']))}</td><td class='l'>{e(owner_text(ip))}</td>"
            f"<td class='l'>{''.join(tags) or '<span class=muted>-</span>'}</td>"
            f"<td>{hhmm(ip['first_t'])}&ndash;{hhmm(ip['last_t'])}</td><td>{n(int(ip['events']))}</td>"
            f"<td>{others}</td></tr>"
        )
    style = "--h:#7a5500;--ht:#fdf6e3;--hb:#c9a227"
    return (
        f"<h2>IP addresses ({len(f.ips)})</h2><div class='tbl'><table class='ipt' style='{style}'><thead>{head}"
        f"</thead><tbody>{''.join(body)}</tbody></table></div>"
        f"<p class='muted'>Highlighted: outside {e(country_name(home))} or flagged. Brief: {brief_rows} events or "
        "fewer on that IP.</p>"
    )


def _stretch_table(f: UserFacts) -> str:
    head = (
        "<tr><th class='l'>Country</th><th>From</th><th>To</th><th>Events</th><th>IPs</th>"
        "<th class='l'>Then</th><th>Minutes later</th></tr>"
    )
    body = []
    for s in f.stretches[:60]:
        gap = int(round(s["gap_min"])) if s["gap_min"] is not None else None
        body.append(
            f"<tr><td class='l'>{e(country_name(s['country']))}</td>"
            f"<td>{hhmm(s['start_t'])}</td><td>{hhmm(s['end_t'])}</td><td>{n(int(s['events']))}</td><td>{s['ips']}</td>"
            f"<td class='l'>{e(country_name(s['next_country'])) if s['next_country'] else '-'}</td>"
            f"<td>{'-' if gap is None else n(gap)}</td></tr>"
        )
    more = (
        f"<p class='muted'>Showing the first 60 of {len(f.stretches)} stretches.</p>" if len(f.stretches) > 60 else ""
    )
    style = "--h:#3d4148;--ht:#f0f1f2;--hb:#c3c7cc"
    return (
        f"<h2>Country timeline ({f.changes} {'change' if f.changes == 1 else 'changes'})</h2><div class='tbl'>"
        f"<table style='{style}'><thead>{head}</thead><tbody>{''.join(body)}</tbody></table></div>{more}"
    )


def render_user_report(
    f: UserFacts,
    v: dict,
    window: tuple[datetime, datetime],
    home: str,
    ip_db: dict,
    brief_rows: int = 3,
) -> str:
    start, end = window
    generated = datetime.now()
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
  <h1>{TITLE} &middot; Account review</h1>
  <div class="meta"><span>Account: <b>{e(f.user_id)}</b></span>
    <span>Window (log time): <b>{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M}</b></span>
    <span>Generated: <b>{generated:%d %b %Y, %H:%M}</b></span>
    <span>IP data: <a href="https://db-ip.com">DB-IP</a> {e(ip_db.get("dbip_month", ""))}</span></div>
</header>
{_answer(v, f, home, v.get("model", ""))}
{_tiles(f)}
{_flags(f, brief_rows)}
{_timeline(f, start, end)}
{_ip_table(f, home, brief_rows)}
{_stretch_table(f)}
</body>
</html>"""
