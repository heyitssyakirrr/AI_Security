"""The daily report: one HTML page for the whole window (like ODD's job 4 report). No internet or script needed.

The list filters (All / High risk / Unsure / Low risk / Not finished) are radio buttons styled with CSS only.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from app.cards import country_name
from app.facts import REASONS
from app.reports.style import BASE_CSS, RISK, TITLE, e, n

ORDER = ["high risk", "unsure", "low risk", "not finished"]
KEYS = {"high risk": "high", "unsure": "unsure", "low risk": "low", "not finished": "waiting"}
REASON_SHORT = {
    "cloud_or_tor": "Cloud or Tor IP",
    "foreign_ip": "IP outside Malaysia",
    "shared_minor_ip": "IP shared briefly by many",
    "many_ips_fast": "Many new IPs in one hour",
    "random_check": "Random check",
}

CSS = (
    BASE_CSS
    + """
.card { background: #fff; border: 1px solid #e3e5e9; border-radius: 10px; }
.pick { position: absolute; opacity: 0; pointer-events: none; }
.sum { display: grid; grid-template-columns: 220px 1fr; overflow: hidden; margin-top: 16px; }
.total { background: #2f3338; padding: 16px 20px; display: flex; flex-direction: column; justify-content: center; }
label.total, label.seg { cursor: pointer; }
.total .tl { color: #c9ccd1; } .total .tn { color: #fff; font-size: 36px; } .total .ts { color: #c9ccd1; }
.segs { display: grid; grid-template-columns: repeat(4, 1fr); }
.seg { padding: 14px 18px; border-left: 1px solid #e3e5e9; border-top: 4px solid var(--c); display: flex;
  flex-direction: column; transition: background .15s; }
label.seg:hover { background: var(--t); }
.tl { font-size: 12.5px; font-weight: 800; text-transform: uppercase; letter-spacing: .5px; color: var(--c); }
.tn { font-size: 30px; font-weight: 700; color: var(--c); line-height: 1.2; font-variant-numeric: tabular-nums; }
.ts { font-size: 12.5px; color: #4b5059; display: flex; align-items: center; gap: 6px; }
.pc { font-weight: 700; color: var(--c); background: var(--t); padding: 0 7px; border-radius: 999px; }
.cards { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 12px; }
.cards .card { padding: 0; overflow: hidden; border-top: 4px solid var(--c); }
.ch { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding: 12px 16px 2px; }
.ch h2 { margin: 0; font-size: 13px; text-transform: uppercase; letter-spacing: .5px; color: var(--c); font-weight: 800; }
.ch .n { font-size: 22px; font-weight: 700; color: var(--c); font-variant-numeric: tabular-nums; }
.cb { padding: 6px 16px 12px; }
.bar { display: grid; grid-template-columns: minmax(0, 170px) minmax(60px, 1fr) 70px; align-items: center; gap: 8px;
  margin: 6px 0; font-size: 13px; }
.bl { color: #3d4148; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.track { background: #f0f1f2; border-radius: 4px; height: 14px; position: relative; overflow: hidden; }
.fill { position: absolute; left: 0; top: 0; height: 14px; border-radius: 4px; min-width: 3px; }
.bv { font-weight: 700; color: #1c1f26; text-align: right; font-variant-numeric: tabular-nums; }
.bv small { color: #b3261e; font-weight: 700; }
p.none { margin: 6px 0; color: #6b7280; font-size: 13px; }
.callout { margin: 0 16px 14px; padding: 8px 12px; border-radius: 8px; background: #fbe7e5; color: #b3261e;
  font-weight: 700; font-size: 13.5px; }
.callout small { display: block; font-weight: 400; color: #8a3a33; font-size: 11.5px; }
.callout.ok { background: #eef7f1; color: #1c7a4d; } .callout.ok small { color: #14593a; }
.list { margin-top: 12px; padding: 0; overflow: hidden; }
.list .top { padding: 14px 18px 10px; border-bottom: 1px solid #eeeeeb; }
.list .top h2 { margin: 0; font-size: 13px; text-transform: uppercase; letter-spacing: .5px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.chip { font-size: 13px; padding: 4px 11px; border-radius: 999px; border: 1px solid #d3d6db; cursor: pointer;
  color: #3d4148; background: #fff; }
.chip b { margin-left: 3px; }
.scroll { max-height: 560px; overflow: auto; }
table.rows th { position: sticky; top: 0; z-index: 1; background: #f7f7f5; text-align: left; font-size: 11.5px;
  color: #6b7280; padding: 8px 14px; border-bottom: 1px solid #e3e5e9; }
table.rows td { text-align: left; padding: 9px 14px; border-bottom: 1px solid #f0f0ee; vertical-align: top; }
table.rows tbody tr { display: none; }
table.rows tbody tr:hover td { background: #fafaf8; }
td.ai { white-space: normal; min-width: 380px; }
td.ai .why { display: block; color: #4b5059; font-size: 12.5px; margin-top: 2px; }
td.ai .warn { display: block; color: #8a6100; font-size: 12px; }
.risk { display: inline-block; min-width: 78px; text-align: center; color: #fff; font-size: 11.5px; font-weight: 700;
  border-radius: 999px; padding: 2px 8px; }
a.uid { font-weight: 700; color: #0b57d0; text-decoration: none; font-family: Consolas, "Courier New", monospace; }
.health { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px 24px; font-size: 13.5px; }
.health .k { display: block; font-size: 11.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .5px;
  color: #6b7280; }
@media (max-width: 980px) { .cards, .sum, .health { grid-template-columns: 1fr; } .segs { grid-template-columns: 1fr 1fr; } }
"""
)


def _bars(items: list[tuple[str, int, int]], colour: str, empty: str) -> str:
    """(label, value, of them high risk) rows as bars."""
    if not items:
        return f"<p class='none'>{e(empty)}</p>"
    top = max(v for _, v, _ in items) or 1
    return "".join(
        f"<div class='bar'><span class='bl' title='{e(label)}'>{e(label)}</span><span class='track'>"
        f"<span class='fill' style='width:{v / top * 100:.1f}%;background:{colour}'></span></span>"
        f"<span class='bv'>{n(v)}{f' <small>{n(h)} high</small>' if h else ''}</span></div>"
        for label, v, h in items
    )


def render_daily_report(
    window: tuple[datetime, datetime],
    window_name: str,
    job1: dict,
    rows: list[dict],
    in_progress: bool,
    ip_db: dict,
    health: dict,
) -> str:
    """`rows`: one per chosen user: user_id, risk (or 'not finished'), summary, evidence, reasons, countries, owners,
    status, check_note, report (relative link)."""
    start, end = window
    generated = datetime.now()
    by_risk = Counter(r["risk"] for r in rows)
    chosen = len(rows)

    # Summary bar: chosen users and their outcomes (they add up to the total).
    segs = "".join(
        f"<label for='show-{KEYS[k]}' class='seg' style='--c:{RISK[k][0]};--t:{RISK[k][1]}'>"
        f"<span class='tl'>{RISK[k][2].title() if k != 'not finished' else 'Not finished'}</span>"
        f"<span class='tn'>{n(by_risk.get(k, 0))}</span><span class='ts'><span class='pc'>"
        f"{(by_risk.get(k, 0) / chosen * 100 if chosen else 0):.0f}%</span>of chosen</span></label>"
        for k in ORDER
    )
    summary = (
        f"<section class='card sum'><label for='show-all' class='total'><span class='tl'>Chosen for the AI</span>"
        f"<span class='tn'>{n(chosen)}</span><span class='ts'>of {n(job1['users'])} users in the window "
        f"({chosen / max(job1['users'], 1) * 100:.1f}%)</span></label><div class='segs'>{segs}</div></section>"
    )

    # Card 1: why users were chosen, and how many of each became high risk.
    reason_rows = []
    for reason in REASONS:
        members = [r for r in rows if reason in r["reasons"]]
        if members:
            reason_rows.append((REASON_SHORT[reason], len(members), sum(r["risk"] == "high risk" for r in members)))
    random_rows = [r for r in rows if "random_check" in r["reasons"] and r["risk"] != "not finished"]
    random_high = sum(r["risk"] == "high risk" for r in random_rows)
    callout = (
        (
            f"<div class='callout'>{n(random_high)} of {n(len(random_rows))} random-check users came back high risk"
            "<small>Users the rules did not choose: the rules may be missing something. Look at these first.</small>"
            "</div>"
        )
        if random_high
        else (
            f"<div class='callout ok'>0 of {n(len(random_rows))} random-check users came back high risk"
            "<small>The random 1% sample of users the rules did not choose found nothing new.</small></div>"
        )
    )
    card1 = (
        f"<div class='card' style='--c:#3d4148'><div class='ch'><h2>Chosen because</h2><span class='n'>{n(chosen)}"
        f"</span></div><div class='cb'>{_bars(reason_rows, '#3d4148', 'No users chosen.')}</div>{callout}</div>"
    )

    high = [r for r in rows if r["risk"] == "high risk"]
    countries = Counter(c for r in high for c in r["countries"] if c != "MY")
    owners = Counter(o for r in high for o in r["foreign_owners"])
    card2 = (
        f"<div class='card' style='--c:{RISK['high risk'][0]}'><div class='ch'><h2>High risk by country</h2>"
        f"<span class='n'>{n(len(high))}</span></div><div class='cb'>"
        + _bars(
            [(country_name(c), v, 0) for c, v in countries.most_common(8)],
            RISK["high risk"][0],
            "No high-risk users with an IP outside Malaysia.",
        )
        + "</div></div>"
    )
    card3 = (
        f"<div class='card' style='--c:#6d4c9f'><div class='ch'><h2>High risk by network owner</h2>"
        f"<span class='n'>{n(len(owners))}</span></div><div class='cb'>"
        + _bars([(o, v, 0) for o, v in owners.most_common(8)], "#6d4c9f", "No unusual network owners.")
        + "<p class='none'>Owners of the IPs outside Malaysia or in cloud, hosting or Tor ranges.</p></div></div>"
    )

    # The list, high risk first.
    rank = {k: i for i, k in enumerate(ORDER)}
    body = []
    for r in sorted(rows, key=lambda r: (rank.get(r["risk"], 9), -r["priority"], r["user_id"])):
        colour = RISK.get(r["risk"], RISK["unsure"])[0]
        key = KEYS.get(r["risk"], "unsure")
        if r["risk"] == "not finished":
            ai = "<span class='muted'>Not analysed by the AI yet.</span>"
        else:
            ai = e(r["summary"])
            if r.get("evidence"):
                ai += f"<span class='why'>{e(' · '.join(r['evidence'][:2]))}</span>"
            if r.get("status") == "ai_failed":
                ai += "<span class='warn'>Not assessed by the AI: review by hand.</span>"
            elif r.get("check_note"):
                ai += "<span class='warn'>Check the numbers against the facts.</span>"
        link = (
            f"<a class='uid' href='{e(r['report'])}'>{e(r['user_id'])}</a>"
            if r.get("report")
            else f"<span class='mono'>{e(r['user_id'])}</span>"
        )
        reasons = "".join(f"<span class='tag reason'>{e(REASON_SHORT[x])}</span>" for x in r["reasons"])
        body.append(
            f"<tr class='g-all g-{key}'><td>{link}</td><td><span class='risk' style='background:{colour}'>"
            f"{e(r['risk'])}</span></td><td>{reasons}</td>"
            f"<td>{e(', '.join(country_name(c) for c in r['countries'][:4]))}</td>"
            f"<td class='ai'>{ai}</td></tr>"
        )
    filters = [("all", "All", chosen, "#3d4148")] + [
        (KEYS[k], k.capitalize(), by_risk.get(k, 0), RISK[k][0]) for k in ORDER
    ]
    radios = "".join(
        f"<input type='radio' name='show' id='show-{key}' class='pick'{' checked' if key == 'high' else ''}>"
        for key, *_ in filters
    )
    chips = "".join(
        f"<label for='show-{key}' class='chip c-{key}' style='--c:{c}'>{e(label)} <b>{n(v)}</b></label>"
        for key, label, v, c in filters
    )
    filter_css = "".join(
        f"#show-{key}:checked ~ .list tr.g-{key} {{ display: table-row; }}\n"
        f"#show-{key}:checked ~ .list .c-{key} {{ background: var(--c); color: #fff; border-color: var(--c); }}\n"
        for key, *_ in filters
    )
    listing = (
        f"<section class='card list'><div class='top'><h2>Users</h2><div class='chips'>{chips}</div></div>"
        f"<div class='scroll'><table class='rows'><thead><tr><th>User ID</th><th>Risk</th><th>Chosen because</th>"
        f"<th>Countries</th><th>AI insight</th></tr></thead><tbody>{''.join(body)}</tbody></table></div></section>"
    )

    notes = []
    if in_progress:
        notes.append(
            f"<div class='info'><b>In progress:</b> the users the AI finished by {generated:%H:%M}; "
            f"{n(by_risk.get('not finished', 0))} are still waiting.</div>"
        )
    elif by_risk.get("not finished"):
        notes.append(
            f"<div class='note'><b>Not finished:</b> {n(by_risk['not finished'])} chosen users were not "
            "analysed (cutoff or stopped). Run job 2 again to finish them.</div>"
        )
    health_rows = [
        ("Rows read", n(job1["rows"])),
        ("Users in the window", n(job1["users"])),
        ("Distinct IPs", n(job1["distinct_ips"])),
        ("IPs not found in the IP database", f"{n(job1['ips_not_found'])} ({job1['ip_not_found_share'] * 100:.1f}%)"),
        (
            "IP database",
            f"DB-IP {ip_db.get('dbip_month', '?')}, downloaded {str(ip_db.get('downloaded_at', '?'))[:10]}",
        ),
        ("AI calls", n(health.get("calls", 0))),
        ("Average seconds per user", f"{health.get('avg_seconds', 0):.1f}"),
        ("Answers retried", n(health.get("retries", 0))),
        ("Second looks with thinking", n(health.get("thinking", 0))),
    ]
    health_html = "".join(f"<div><span class='k'>{k}</span>{e(v)}</div>" for k, v in health_rows)
    badge = " <span class='badge'>In progress</span>" if in_progress else ""
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{TITLE} &middot; Daily report &middot; {start:%d %b %Y}</title>
<style>
{CSS}
{filter_css}
</style>
</head>
<body>
<header>
  <h1>{TITLE} &middot; Daily report{badge}</h1>
  <div class="meta"><span>Window <b>{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M}</b></span>
    <span>Generated <b>{generated:%d %b %Y, %H:%M}</b></span></div>
</header>
{"".join(notes)}
{radios}
{summary}
<section class="cards">{card1}{card2}{card3}</section>
{listing}
<h2>Run health</h2><div class="panel health">{health_html}</div>
<footer>"High risk" means the IP pattern does not fit one real customer; it does not confirm a takeover (the log has
no login result). All verdicts are written by a local AI and checked by code for numbers; review before acting.
&middot; Window {e(window_name)} &middot; IP data: DB-IP Lite, <a href="https://db-ip.com">db-ip.com</a>, CC BY 4.0.</footer>
</body>
</html>"""
