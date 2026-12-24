"""The daily report: one HTML page for the whole window. No internet or script needed.

The list filters (All / High risk / Low risk / Not yet assessed) are radio buttons styled with CSS only.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from app.cards import hhmm
from app.countries import country_name
from app.facts import REASONS
from app.reports.style import BASE_CSS, RISK, TITLE, e, n

ORDER = ["high risk", "low risk", "not assessed"]
KEYS = {"high risk": "high", "low risk": "low", "not assessed": "waiting"}
LABELS = {"high risk": "High risk", "low risk": "Low risk", "not assessed": "Not yet assessed"}
REASON_SHORT = {
    "cloud_or_tor": "Tor or cloud IP",
    "shared_brief_ip": "IP used briefly by many",
    "foreign_ip": "IP outside {home}",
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
.segs { display: grid; grid-template-columns: repeat(3, 1fr); }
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
.list { margin-top: 12px; padding: 0; overflow: hidden; }
.list .top { padding: 14px 18px 10px; border-bottom: 1px solid #eeeeeb; }
.list .top h2, .shared h2 { margin: 0; font-size: 13px; text-transform: uppercase; letter-spacing: .5px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.chip { font-size: 13px; padding: 4px 11px; border-radius: 999px; border: 1px solid #d3d6db; cursor: pointer;
  color: #3d4148; background: #fff; }
.chip b { margin-left: 3px; }
.scroll { max-height: 560px; overflow: auto; }
table.rows { table-layout: fixed; }
table.rows th { position: sticky; top: 0; z-index: 1; background: #f7f7f5; text-align: left; font-size: 11.5px;
  color: #6b7280; padding: 8px 14px; border-bottom: 1px solid #e3e5e9; }
table.rows td { text-align: left; padding: 9px 14px; border-bottom: 1px solid #f0f0ee; vertical-align: top;
  white-space: normal; overflow-wrap: anywhere; }
table.rows tbody tr { display: none; }
table.rows tbody tr:hover td { background: #fafaf8; }
.clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.pattern { display: inline-block; font-size: 11.5px; color: #1c1f26; background: #f0f1f2; padding: 1px 8px;
  border-radius: 999px; margin-bottom: 3px; }
.warn { display: block; color: #8a6100; font-size: 12px; }
.risk { display: inline-block; text-align: center; color: #fff; font-size: 11.5px; font-weight: 700;
  border-radius: 999px; padding: 2px 8px; }
a.uid { font-weight: 700; color: #0b57d0; text-decoration: none; font-family: Consolas, "Courier New", monospace; }
.shared { margin-top: 12px; padding: 14px 18px; }
.shared td { white-space: normal; }
.shared .accts a { margin-right: 6px; }
.scope { margin-top: 12px; padding: 14px 18px; font-size: 13.5px; }
.scope h2 { margin: 0 0 6px; font-size: 13px; text-transform: uppercase; letter-spacing: .5px; }
.scope ul { margin: 4px 0 10px; padding-left: 20px; }
@media (max-width: 980px) { .cards, .sum { grid-template-columns: 1fr; } .segs { grid-template-columns: 1fr; } }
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


def _link(r: dict) -> str:
    if r.get("report"):
        return f"<a class='uid' href='{e(r['report'])}'>{e(r['user_id'])}</a>"
    return f"<span class='mono'>{e(r['user_id'])}</span>"


def _shared_table(shared_ips: list[dict], by_user: dict[str, dict], brief_rows: int) -> str:
    if not shared_ips:
        body = "<p class='none'>No IP was used briefly by many accounts in this window.</p>"
    else:
        trs = []
        for ip in shared_ips:
            accounts = [by_user[u] for u in ip["accounts"] if u in by_user]
            links = " ".join(_link(r) for r in accounts[:30])
            if len(accounts) > 30:
                links += f" <span class='muted'>and {n(len(accounts) - 30)} more</span>"
            owner = (ip["owner"] or "owner unknown") + (f" (AS{ip['asn']})" if ip["asn"] else "")
            trs.append(
                f"<tr><td class='l mono'>{e(ip['ip'])}</td><td class='l'>{e(country_name(ip['country']))}</td>"
                f"<td class='l'>{e(owner)}</td><td>{n(ip['users'])}</td><td>{n(ip['brief_users'])}</td>"
                f"<td>{hhmm(ip['brief_first'])}&ndash;{hhmm(ip['brief_last'])}</td>"
                f"<td class='l accts'>{links}</td></tr>"
            )
        body = (
            "<div class='tbl'><table><thead><tr><th class='l'>IP address</th><th class='l'>Country</th>"
            "<th class='l'>Network owner</th><th>Accounts</th><th>Brief accounts</th><th>Brief between</th>"
            f"<th class='l'>Accounts on this IP</th></tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
        )
    return (
        f"<section class='card shared'><h2>IPs used briefly by many accounts ({n(len(shared_ips))})</h2>"
        f"<p class='muted'>Each IP: many accounts touched it for {brief_rows} events or fewer. Automated login "
        "tools trying many accounts leave this trace. Busy shared IPs (mobile networks, offices) are not listed "
        f"unless most of their accounts were brief.</p>{body}</section>"
    )


def _scope(home: str) -> str:
    h = e(country_name(home))
    return f"""<section class="card scope"><h2>What this report covers</h2>
<ul><li>Accounts used from an IP outside {h}, through Tor or a published cloud range (AWS, Google Cloud), or on an
IP used briefly by many accounts.</li>
<li>Facts come from the log and published IP lists. The risk and pattern are the AI's assessment, to be verified.</li></ul>
<h2>What it does not cover</h2>
<ul><li>Someone else using the account from {h} networks (the IP looks like the customer's).</li>
<li>Telling a VPN user or a roaming traveller apart from someone else with certainty.</li>
<li>Whether a login succeeded, the device, or what was done in the account (not in the log).</li>
<li>Activity before this window: each window is judged on its own.</li></ul></section>"""


def render_daily_report(
    window: tuple[datetime, datetime],
    job1: dict,
    rows: list[dict],
    shared_ips: list[dict],
    in_progress: bool,
    ip_db: dict,
    home: str,
    brief_rows: int = 3,
) -> str:
    """`rows`: one per chosen account: user_id, priority, reasons, countries, foreign_owners, risk (high risk,
    low risk or not assessed), pattern, summary, status, check_note, report (relative link).
    `shared_ips`: ip, country, asn, owner, users, brief_users, brief_first, brief_last, accounts (IDs)."""
    start, end = window
    generated = datetime.now()
    by_risk = Counter(r["risk"] for r in rows)
    chosen = len(rows)
    waiting = by_risk.get("not assessed", 0)
    short = {k: v.format(home=country_name(home)) for k, v in REASON_SHORT.items()}

    segs = "".join(
        f"<label for='show-{KEYS[k]}' class='seg' style='--c:{RISK[k][0]};--t:{RISK[k][1]}'>"
        f"<span class='tl'>{LABELS[k]}</span><span class='tn'>{n(by_risk.get(k, 0))}</span>"
        f"<span class='ts'><span class='pc'>{(by_risk.get(k, 0) / chosen * 100 if chosen else 0):.0f}%</span>"
        "of selected</span></label>"
        for k in ORDER
    )
    summary = (
        f"<section class='card sum'><label for='show-all' class='total'><span class='tl'>Accounts selected</span>"
        f"<span class='tn'>{n(chosen)}</span><span class='ts'>of {n(job1['users'])} accounts in the window "
        f"({chosen / max(job1['users'], 1) * 100:.1f}%)</span></label><div class='segs'>{segs}</div></section>"
    )

    reason_rows = []
    for reason in REASONS:
        members = [r for r in rows if reason in r["reasons"]]
        if members:
            reason_rows.append((short[reason], len(members), sum(r["risk"] == "high risk" for r in members)))
    card1 = (
        f"<div class='card' style='--c:#3d4148'><div class='ch'><h2>Selected because</h2><span class='n'>{n(chosen)}"
        f"</span></div><div class='cb'>{_bars(reason_rows, '#3d4148', 'No accounts selected.')}"
        "<p class='none'>An account can match more than one rule.</p></div></div>"
    )
    high = [r for r in rows if r["risk"] == "high risk"]
    countries = Counter(c for r in high for c in r["countries"] if c != home)
    owners = Counter(o for r in high for o in r["foreign_owners"])
    card2 = (
        f"<div class='card' style='--c:{RISK['high risk'][0]}'><div class='ch'><h2>High risk by country</h2>"
        f"<span class='n'>{n(len(high))}</span></div><div class='cb'>"
        + _bars(
            [(country_name(c), v, 0) for c, v in countries.most_common(8)],
            RISK["high risk"][0],
            f"No high-risk accounts with an IP outside {country_name(home)}.",
        )
        + "</div></div>"
    )
    card3 = (
        f"<div class='card' style='--c:#6d4c9f'><div class='ch'><h2>High risk by network owner</h2>"
        f"<span class='n'>{n(len(owners))}</span></div><div class='cb'>"
        + _bars([(o, v, 0) for o, v in owners.most_common(8)], "#6d4c9f", "No network owners to show.")
        + f"<p class='none'>Owners of IPs outside {e(country_name(home))} or flagged.</p></div></div>"
    )

    rank = {k: i for i, k in enumerate(ORDER)}
    body = []
    for r in sorted(rows, key=lambda r: (rank.get(r["risk"], 9), -r["priority"], -len(r["countries"]), r["user_id"])):
        colour = RISK.get(r["risk"], RISK["not assessed"])[0]
        key = KEYS.get(r["risk"], "waiting")
        if r["risk"] == "not assessed":
            ai = "<span class='muted'>Not assessed by the AI yet: run job 2 again.</span>"
        else:
            pattern = f"<span class='pattern'>{e(r['pattern'])}</span><br>" if r.get("pattern") else ""
            ai = f"{pattern}<span class='clamp' title='{e(r['summary'])}'>{e(r['summary'])}</span>"
            if r.get("check_note"):
                ai += "<span class='warn'>Check the answer against the facts.</span>"
        reasons = "".join(f"<span class='tag reason'>{e(short[x])}</span>" for x in r["reasons"])
        body.append(
            f"<tr class='g-all g-{key}'><td>{_link(r)}</td><td><span class='risk' style='background:{colour}'>"
            f"{e(LABELS.get(r['risk'], r['risk']))}</span></td><td>{ai}</td><td>{reasons}</td>"
            f"<td>{e(', '.join(country_name(c) for c in r['countries'][:4]))}</td></tr>"
        )
    filters = [("all", "All", chosen, "#3d4148")] + [(KEYS[k], LABELS[k], by_risk.get(k, 0), RISK[k][0]) for k in ORDER]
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
        f"<section class='card list'><div class='top'><h2>Accounts</h2><div class='chips'>{chips}</div></div>"
        "<div class='scroll'><table class='rows'><colgroup><col style='width:13%'><col style='width:12%'>"
        "<col style='width:43%'><col style='width:17%'><col style='width:15%'></colgroup>"
        "<thead><tr><th>Account</th><th>Risk</th><th>AI assessment</th><th>Selected because</th><th>Countries</th>"
        f"</tr></thead><tbody>{''.join(body)}</tbody></table></div></section>"
    )

    notes = []
    if in_progress:
        notes.append(
            f"<div class='info'><b>In progress:</b> the accounts the AI finished by {generated:%H:%M}; "
            f"{n(waiting)} are still waiting.</div>"
        )
    elif waiting:
        notes.append(
            f"<div class='note'><b>Partial report:</b> {n(waiting)} of {n(chosen)} selected accounts are not yet "
            "assessed (cutoff, stop or no valid AI answer). Run job 2 again, then job 3.</div>"
        )
    badge = (
        " <span class='badge'>In progress</span>"
        if in_progress
        else (" <span class='badge'>Partial</span>" if waiting else "")
    )
    by_user = {r["user_id"]: r for r in rows}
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
  <div class="meta"><span>Window (log time) <b>{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M}</b></span>
    <span>Generated <b>{generated:%d %b %Y, %H:%M}</b></span>
    <span>IP data: <a href="https://db-ip.com">DB-IP</a> {e(ip_db.get("dbip_month", ""))}</span></div>
</header>
{"".join(notes)}
{radios}
{summary}
<section class="cards">{card1}{card2}{card3}</section>
{listing}
{_shared_table(shared_ips, by_user, brief_rows)}
{_scope(home)}
</body>
</html>"""
