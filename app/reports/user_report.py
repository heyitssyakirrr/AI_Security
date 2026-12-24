"""The user report: one HTML page per chosen account. No internet or script needed.

Top: the AI assessment in one panel. Below: the account activity the AI was given (worked out by code), so an
analyst can check the assessment.
"""

from __future__ import annotations

from datetime import datetime

from app.cards import UserFacts, hhmm
from app.countries import country_name
from app.reports.style import (
    BASE_CSS,
    COUNTRY_COLOURS,
    FIT_LABEL,
    RISK,
    TITLE,
    check_note_text,
    e,
    n,
    pattern_label,
)

MAX_SEQUENCE_ROWS = 500  # the country sequence scrolls in its box; very long ones are cut here

CSS = (
    BASE_CSS
    + """
.assess { background: #fff; border: 1px solid #e3e5e9; border-top: 5px solid var(--c); border-radius: 10px; }
.assess .head { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 16px; padding: 14px 22px; }
.assess .risk { font-size: 15px; font-weight: 800; letter-spacing: .6px; color: #fff; background: var(--c);
  padding: 4px 14px; border-radius: 6px; }
.assess .action { font-size: 15px; font-weight: 700; color: var(--c); }
.assess .label { margin-left: auto; font-size: 15px; color: #1c1f26; }
.assess .summary { padding: 14px 22px 4px; font-size: 17px; font-weight: 600; color: #1c1f26; line-height: 1.45;
  border-top: 1px solid #e3e5e9; }
.assess dl { display: grid; grid-template-columns: 170px 1fr; margin: 0; padding: 6px 22px 14px; }
.assess dt { padding: 9px 0; font-size: 13px; font-weight: 700; letter-spacing: .4px; text-transform: uppercase;
  color: #1c1f26; border-top: 1px solid #f0f0ee; }
.assess dd { margin: 0; padding: 8px 0; font-size: 15px; color: #1c1f26; border-top: 1px solid #f0f0ee; }
.assess dd ul { margin: 0; padding-left: 18px; }
.assess dd li { margin: 1px 0; }
.assess .note { margin: 0 22px 16px; }
.fit { display: inline-block; font-size: 13px; font-weight: 700; padding: 1px 10px; border-radius: 4px; margin-right: 8px; }
.fit.bad { background: #fdecea; color: #b3261e; }
.fit.warn { background: #fff4d6; color: #7a5500; }
.fit.ok { background: #e6f4ec; color: #1c7a4d; }
.fit.neutral { background: #eef1f6; color: #2f4f80; }
.timeline { background: #fff; border: 1px solid #e3e5e9; border-radius: 8px; padding: 14px 18px 8px; }
.trow { display: grid; grid-template-columns: 150px 1fr; align-items: center; gap: 10px; margin: 6px 0;
  font-size: 14px; font-weight: 600; color: #1c1f26; }
.track { position: relative; height: 18px; background: #f0f1f2; border-radius: 4px; }
.seg { position: absolute; top: 0; height: 18px; border-radius: 2px; min-width: 2px; }
.axis { display: grid; grid-template-columns: 150px 1fr; gap: 10px; font-size: 12.5px; color: #3d4148; }
.ticks { position: relative; height: 18px; }
.ticks span { position: absolute; transform: translateX(-50%); }
.tbl td { font-size: 14px; }
@media (max-width: 900px) { .tiles { grid-template-columns: 1fr 1fr; } .assess dl { grid-template-columns: 1fr; }
  .assess .label { margin-left: 0; } }
"""
)


def _assessment(v: dict) -> str:
    colour, _tint, name, action = RISK.get(v["risk"], RISK["not assessed"])
    if v.get("status") == "ai_failed" or v["risk"] not in ("high risk", "low risk"):
        return f"""
<section class="assess" style="--c:{colour}">
  <div class="head"><span class="risk">{name}</span><span class="action">{action}</span></div>
  <div class="summary">The AI could not give a valid answer for this account. The activity below can be reviewed
    in the meantime.</div>
</section>"""
    label = (
        f"<span class='label'>Assessment: <b>{e(pattern_label(v['pattern']))}</b></span>" if v.get("pattern") else ""
    )
    rows = []
    if v.get("evidence"):
        rows.append(("Key findings", "<ul>" + "".join(f"<li>{e(x)}</li>" for x in v["evidence"]) + "</ul>"))
    if v.get("reason"):
        rows.append(("Rationale", e(v["reason"])))
    if v.get("travel_check"):
        text, kind = FIT_LABEL.get(v.get("travel_fit", ""), ("", ""))
        fit = f"<span class='fit {kind}'>{e(text)}</span>" if text else ""
        rows.append(("Travel feasibility", fit + e(v["travel_check"])))
    items = "".join(f"<dt>{label_}</dt><dd>{value}</dd>" for label_, value in rows)
    notes = "".join(f"<div class='note'>{e(check_note_text(x))}</div>" for x in v.get("check_note") or [])
    return f"""
<section class="assess" style="--c:{colour}">
  <div class="head"><span class="risk">{name}</span><span class="action">{action}</span>{label}</div>
  <div class="summary">{e(v["summary"])}</div>
  {f"<dl>{items}</dl>" if items else ""}{notes}
</section>"""


def _tiles(f: UserFacts) -> str:
    gap = f.shortest_gap
    if gap is None:
        gap_num, gap_sub = "-", "One country only"
    else:
        gap_num, gap_sub = f"{gap['gap_min']} min", f"{country_name(gap['from'])} to {country_name(gap['to'])}"
    tiles = [
        ("#3d4148", n(f.events), "App activities", ""),
        ("#0b57d0", n(f.ip_count), "Internet addresses", ""),
        ("#c9a227", n(len(f.countries)), "Countries", ", ".join(country_name(c) for c in f.countries[:3])),
        ("#6d4c9f", gap_num, "Fastest change of country", gap_sub),
    ]
    return (
        "<section class='tiles'>"
        + "".join(
            f"<div class='tile' style='border-top-color:{c}'><div class='num'>{e(num)}</div><div class='lbl'>{lbl}</div>"
            + (f"<div class='sub'>{e(sub)}</div>" if sub else "")
            + "</div>"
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
                f"{s['events']} activities' style='left:{left:.2f}%;width:{width:.2f}%;"
                f"background:{colours.get(code, '#3d4148')}'></span>"
            )
        rows.append(
            f"<div class='trow'><span>{e(country_name(code))}</span><div class='track'>{''.join(segs)}</div></div>"
        )
    hours = int(span // 3600)
    ticks = "".join(
        f"<span style='left:{h * 3600 / span * 100:.2f}%'>{(start.hour + h) % 24:02d}:00</span>"
        for h in range(0, hours + 1, 2)
    )
    axis = f"<div class='axis'><span></span><div class='ticks'>{ticks}</div></div>"
    return f"<h2>Activity by country</h2><div class='timeline'>{''.join(rows)}{axis}</div>"


def _ip_table(f: UserFacts, home: str) -> str:
    head = (
        "<tr><th class='l'>Address</th><th class='l'>Country</th><th class='l'>Provider</th>"
        "<th class='l'>Warning</th><th>Active</th><th>Activities</th><th>Other accounts</th></tr>"
    )
    body = []
    for ip in f.ips:
        tags = []
        if ip["cloud"]:
            tags.append("<span class='tag red'>Cloud server</span>")
        if ip["tor"]:
            tags.append("<span class='tag red'>Anonymity network</span>")
        if ip["shared_brief"]:
            tags.append("<span class='tag red'>Shared short logins</span>")
        if (ip["country"] or "??") != home:
            tags.append(f"<span class='tag amber'>Outside {e(country_name(home))}</span>")
        others = n(int(ip["other_users"]))
        if int(ip["other_brief_users"]):
            others += f" ({n(int(ip['other_brief_users']))} with short logins)"
        body.append(
            f"<tr{' class=hit' if tags else ''}><td class='l mono'>{e(ip['ip'])}</td>"
            f"<td class='l'>{e(country_name(ip['country']))}</td><td class='l wrap'>{e(ip['owner'] or 'Unknown provider')}</td>"
            f"<td class='l wrap'>{''.join(tags) or '-'}</td>"
            f"<td>{hhmm(ip['first_t'])}&ndash;{hhmm(ip['last_t'])}</td><td>{n(int(ip['events']))}</td>"
            f"<td>{others}</td></tr>"
        )
    return (
        f"<h2>Internet addresses ({len(f.ips)})</h2><div class='tbl'><table><thead>{head}"
        f"</thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def _sequence(f: UserFacts) -> str:
    head = (
        "<tr><th class='l'>Country</th><th>From</th><th>To</th><th>Activities</th><th>Addresses</th>"
        "<th class='l'>Next country</th><th>Gap (min)</th></tr>"
    )
    body = []
    for s in f.stretches[:MAX_SEQUENCE_ROWS]:
        gap = int(round(s["gap_min"])) if s["gap_min"] is not None else None
        body.append(
            f"<tr><td class='l'>{e(country_name(s['country']))}</td>"
            f"<td>{hhmm(s['start_t'])}</td><td>{hhmm(s['end_t'])}</td><td>{n(int(s['events']))}</td><td>{s['ips']}</td>"
            f"<td class='l'>{e(country_name(s['next_country'])) if s['next_country'] else '-'}</td>"
            f"<td>{'-' if gap is None else n(gap)}</td></tr>"
        )
    if len(f.stretches) > MAX_SEQUENCE_ROWS:
        body.append(f"<tr class='more'><td colspan='7'>{n(len(f.stretches) - MAX_SEQUENCE_ROWS)} more rows</td></tr>")
    title = "no change of country" if not f.changes else f"{n(f.changes)} {'change' if f.changes == 1 else 'changes'}"
    return (
        f"<h2>Country sequence ({title})</h2><div class='tbl scroll'>"
        f"<table><thead>{head}</thead><tbody>{''.join(body)}</tbody></table></div>"
    )


def render_user_report(
    f: UserFacts,
    v: dict,
    window: tuple[datetime, datetime],
    home: str,
    ip_db: dict,
    brief_rows: int = 3,  # kept for callers; the page no longer explains the short-login rule
) -> str:
    start, end = window
    generated = datetime.now()
    month = ip_db.get("dbip_month", "")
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
    <span>Period: <b>{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M}</b></span>
    <span>Report date: <b>{generated:%d %b %Y, %H:%M}</b></span></div>
</header>
<div class="part">AI assessment</div>
{_assessment(v)}
<div class="part">Account activity</div>
{_tiles(f)}
{_timeline(f, start, end)}
{_ip_table(f, home)}
{_sequence(f)}
<footer>IP data: <a href="https://db-ip.com">DB-IP</a>{(" " + e(month)) if month else ""}.</footer>
</body>
</html>"""
