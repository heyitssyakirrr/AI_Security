"""The daily report: one HTML page for the whole period. No internet or script needed.

Same look as the user report. The filters (All / High risk / Low risk / Not yet assessed) are radio buttons styled
with CSS only: the overview tiles and the chips above the accounts table both switch them.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from app.cards import hhmm
from app.countries import country_name
from app.facts import REASONS
from app.reports.style import BASE_CSS, REASON_LABEL, REASON_TAG, RISK, TITLE, e, n, pattern_label

ORDER = ["high risk", "low risk", "not assessed"]
KEYS = {"high risk": "high", "low risk": "low", "not assessed": "waiting"}
LABELS = {"high risk": "High risk", "low risk": "Low risk", "not assessed": "Not yet assessed"}
MAX_LINKS = 40  # accounts listed per shared address before "and N more"

CSS = (
    BASE_CSS
    + """
.pick { position: absolute; opacity: 0; pointer-events: none; }
label.tile { cursor: pointer; transition: background .15s; }
label.tile:hover { background: #fafaf8; }
.tile .sub b { color: var(--c); }
.panels { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 12px; }
.panel h3 { margin: 0 0 10px; font-size: 13px; font-weight: 800; letter-spacing: .5px; text-transform: uppercase;
  color: #1c1f26; }
.bar { display: grid; grid-template-columns: minmax(0, 1fr) 90px auto; align-items: center; gap: 10px; margin: 7px 0;
  font-size: 14px; }
.bl { color: #1c1f26; line-height: 1.3; }
.track { background: #f0f1f2; border-radius: 4px; height: 12px; position: relative; overflow: hidden; }
.fill { position: absolute; left: 0; top: 0; height: 12px; border-radius: 4px; min-width: 3px; }
.bv { font-weight: 700; color: #1c1f26; text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.bv span { color: #b3261e; font-weight: 600; }
.panel p { margin: 4px 0; font-size: 14px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 0 0 10px; }
.chip { font-size: 13.5px; padding: 4px 12px; border-radius: 999px; border: 1px solid #d3d6db; cursor: pointer;
  color: #1c1f26; background: #fff; }
.chip b { margin-left: 3px; }
.tbl.list { max-height: 620px; overflow: auto; }
table.rows { table-layout: fixed; }
table.rows th, table.rows td { text-align: left; }
table.rows td { padding: 10px 12px; vertical-align: top; white-space: normal; overflow-wrap: anywhere; font-size: 14px; }
table.rows tbody tr { display: none; }
table.rows tbody tr:hover td { background: #fafaf8; }
.risk { display: inline-block; color: #fff; font-size: 12px; font-weight: 800; letter-spacing: .4px; border-radius: 6px;
  padding: 2px 10px; white-space: nowrap; }
.assessment b { display: block; color: #1c1f26; }
.clamp { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.verify { display: block; margin-top: 3px; color: #7a5500; font-size: 13px; font-weight: 600; }
a.uid { font-weight: 700; color: #0b57d0; text-decoration: none; font-family: Consolas, "Courier New", monospace; }
.accts summary { cursor: pointer; color: #0b57d0; font-weight: 600; }
.accts div { margin-top: 6px; line-height: 1.8; }
.accts a, .accts span.mono { margin-right: 8px; }
.scope { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.scope ul { margin: 0; padding-left: 18px; font-size: 14px; }
.scope li { margin: 4px 0; }
@media (max-width: 980px) { .panels, .scope { grid-template-columns: 1fr; } .tiles { grid-template-columns: 1fr 1fr; } }
"""
)


def _bars(items: list[tuple[str, int, int]], colour: str, empty: str) -> str:
    """(label, accounts, of them high risk) rows as bars."""
    if not items:
        return f"<p>{e(empty)}</p>"
    top = max(v for _, v, _ in items) or 1
    return "".join(
        f"<div class='bar'><span class='bl'>{e(label)}</span><span class='track'>"
        f"<span class='fill' style='width:{v / top * 100:.1f}%;background:{colour}'></span></span>"
        f"<span class='bv'>{n(v)}{f' <span>· {n(h)} high risk</span>' if h else ''}</span></div>"
        for label, v, h in items
    )


def _link(r: dict) -> str:
    if r.get("report"):
        return f"<a class='uid' href='{e(r['report'])}'>{e(r['user_id'])}</a>"
    return f"<span class='mono'>{e(r['user_id'])}</span>"


def _shared(shared_ips: list[dict], by_user: dict[str, dict]) -> str:
    title = f"<div class='part'>Shared addresses with many short logins ({n(len(shared_ips))})</div>"
    if not shared_ips:
        return title + "<div class='panel'><p>No shared address with many short logins in this period.</p></div>"
    trs = []
    for ip in shared_ips:
        accounts = [by_user[u] for u in ip["accounts"] if u in by_user]
        high = sum(r["risk"] == "high risk" for r in accounts)
        links = " ".join(_link(r) for r in accounts[:MAX_LINKS])
        if len(accounts) > MAX_LINKS:
            links += f" and {n(len(accounts) - MAX_LINKS)} more"
        listing = (
            f"<details class='accts'><summary>{n(len(accounts))} accounts"
            f"{f', {n(high)} high risk' if high else ''}</summary><div>{links}</div></details>"
            if accounts
            else "-"
        )
        trs.append(
            f"<tr><td class='l mono'>{e(ip['ip'])}</td><td class='l'>{e(country_name(ip['country']))}</td>"
            f"<td class='l wrap'>{e(ip['owner'] or 'Unknown provider')}</td><td>{n(ip['users'])}</td>"
            f"<td>{n(ip['brief_users'])}</td><td>{hhmm(ip['brief_first'])}&ndash;{hhmm(ip['brief_last'])}</td>"
            f"<td class='l wrap'>{listing}</td></tr>"
        )
    return (
        title + "<div class='tbl'><table><thead><tr><th class='l'>Address</th><th class='l'>Country</th>"
        "<th class='l'>Provider</th><th>Accounts</th><th>With short logins</th><th>Short logins</th>"
        f"<th class='l'>Selected accounts</th></tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
    )


def _scope(home: str) -> str:
    h = e(country_name(home))
    return f"""<div class="part">Scope</div>
<section class="scope">
  <div class="panel"><h3>Covered</h3><ul>
    <li>Accounts used from an address outside {h}.</li>
    <li>Accounts used from a cloud server or an anonymity network (Tor).</li>
    <li>Accounts on a shared address with many short logins.</li>
    <li>Changes of country too fast to travel. When one side is a mobile network in {h}, this may be a roaming phone;
      such accounts are marked high risk for review.</li></ul></div>
  <div class="panel"><h3>Not covered</h3><ul>
    <li>Someone else using the account from networks in {h}.</li>
    <li>Someone else using a commercial VPN with no other warning sign.</li>
    <li>Whether a login succeeded, the device used, or the actions taken in the account.</li>
    <li>Activity before this period: each period is assessed on its own.</li></ul></div>
</section>"""


def render_daily_report(
    window: tuple[datetime, datetime],
    job1: dict,
    rows: list[dict],
    shared_ips: list[dict],
    in_progress: bool,
    ip_db: dict,
    home: str,
    brief_rows: int = 3,  # kept for callers; the page no longer explains the short-login rule
) -> str:
    """`rows`: one per chosen account: user_id, priority, reasons, countries, foreign_owners, risk (high risk,
    low risk or not assessed), pattern, summary, status, check_note, report (relative link).
    `shared_ips`: ip, country, asn, owner, users, brief_users, brief_first, brief_last, accounts (IDs)."""
    start, end = window
    generated = datetime.now()
    by_risk = Counter(r["risk"] for r in rows)
    chosen = len(rows)
    waiting = by_risk.get("not assessed", 0)
    home_name = country_name(home)

    tiles = (
        "<label for='show-all' class='tile' style='border-top-color:#3d4148;--c:#3d4148'>"
        f"<div class='num'>{n(chosen)}</div><div class='lbl'>Accounts selected</div>"
        f"<div class='sub'>of {n(job1['users'])} active accounts</div></label>"
    )
    for k in ORDER:
        count = by_risk.get(k, 0)
        share = count / chosen * 100 if chosen else 0
        tiles += (
            f"<label for='show-{KEYS[k]}' class='tile' style='border-top-color:{RISK[k][0]};--c:{RISK[k][0]}'>"
            f"<div class='num'>{n(count)}</div><div class='lbl'>{LABELS[k]}</div>"
            f"<div class='sub'><b>{share:.0f}%</b> of selected</div></label>"
        )

    reason_rows = []
    for reason in REASONS:
        members = [r for r in rows if reason in r["reasons"]]
        if members:
            label = REASON_LABEL[reason].format(home=home_name)
            reason_rows.append((label, len(members), sum(r["risk"] == "high risk" for r in members)))
    high = [r for r in rows if r["risk"] == "high risk"]
    countries = Counter(c for r in high for c in r["countries"] if c != home)
    owners = Counter(o for r in high for o in r["foreign_owners"])
    panels = (
        "<section class='panels'>"
        f"<div class='panel'><h3>Selection criteria</h3>{_bars(reason_rows, '#3d4148', 'No accounts selected.')}</div>"
        "<div class='panel'><h3>High-risk accounts by country</h3>"
        + _bars(
            [(country_name(c), v, 0) for c, v in countries.most_common(8)],
            RISK["high risk"][0],
            f"No high-risk accounts outside {home_name}.",
        )
        + "</div><div class='panel'><h3>High-risk accounts by provider</h3>"
        + _bars([(o, v, 0) for o, v in owners.most_common(8)], "#6d4c9f", "No providers to show.")
        + "</div></section>"
    )

    rank = {k: i for i, k in enumerate(ORDER)}
    body = []
    for r in sorted(rows, key=lambda r: (rank.get(r["risk"], 9), -r["priority"], -len(r["countries"]), r["user_id"])):
        colour = RISK.get(r["risk"], RISK["not assessed"])[0]
        key = KEYS.get(r["risk"], "waiting")
        if r["risk"] == "not assessed":
            ai = "To be assessed in the next run."
        else:
            label = f"<b>{e(pattern_label(r['pattern']))}</b>" if r.get("pattern") else ""
            ai = f"{label}<span class='clamp' title='{e(r['summary'])}'>{e(r['summary'])}</span>"
            if r.get("check_note"):
                ai += "<span class='verify'>Please verify: see the note in the account report.</span>"
        tags = "".join(
            f"<span class='tag {REASON_TAG[x][1]}'>{e(REASON_TAG[x][0].format(home=home_name))}</span>"
            for x in r["reasons"]
        )
        body.append(
            f"<tr class='g-all g-{key}'><td>{_link(r)}</td><td><span class='risk' style='background:{colour}'>"
            f"{e(LABELS.get(r['risk'], r['risk']).upper())}</span></td><td class='assessment'>{ai}</td>"
            f"<td>{tags}</td><td>{e(', '.join(country_name(c) for c in r['countries'][:4]))}</td></tr>"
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
        f"#show-{key}:checked ~ .tbl.list tr.g-{key} {{ display: table-row; }}\n"
        f"#show-{key}:checked ~ .chips .c-{key} {{ background: var(--c); color: #fff; border-color: var(--c); }}\n"
        f"#show-{key}:checked ~ .tiles label[for='show-{key}'] {{ box-shadow: inset 0 0 0 2px var(--c); }}\n"
        for key, *_ in filters
    )
    listing = (
        f"<div class='part'>Accounts</div><div class='chips'>{chips}</div>"
        "<div class='tbl list'><table class='rows'><colgroup><col style='width:12%'><col style='width:13%'>"
        "<col style='width:43%'><col style='width:17%'><col style='width:15%'></colgroup>"
        "<thead><tr><th>Account</th><th>Risk</th><th>Assessment</th><th>Selection criteria</th><th>Countries</th>"
        f"</tr></thead><tbody>{''.join(body)}</tbody></table></div>"
    )

    notes = []
    if in_progress:
        notes.append(
            f"<div class='info'><b>In progress:</b> accounts assessed by {generated:%H:%M}; "
            f"{n(waiting)} are still waiting.</div>"
        )
    elif waiting:
        notes.append(
            f"<div class='note'><b>Partial report:</b> {n(waiting)} of {n(chosen)} selected accounts are not yet "
            "assessed. They will be assessed when job 2 and job 3 run again.</div>"
        )
    badge = (
        " <span class='badge'>In progress</span>"
        if in_progress
        else (" <span class='badge'>Partial</span>" if waiting else "")
    )
    by_user = {r["user_id"]: r for r in rows}
    month = ip_db.get("dbip_month", "")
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
  <div class="meta"><span>Period: <b>{start:%d %b %Y %H:%M} to {end:%d %b %Y %H:%M}</b></span>
    <span>Report date: <b>{generated:%d %b %Y, %H:%M}</b></span></div>
</header>
{"".join(notes)}
{radios}
<div class="part">Overview</div>
<section class="tiles">{tiles}</section>
{panels}
{listing}
{_shared(shared_ips, by_user)}
{_scope(home)}
<footer>IP data: <a href="https://db-ip.com">DB-IP</a>{(" " + e(month)) if month else ""}.</footer>
</body>
</html>"""
