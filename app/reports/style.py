"""Colours and CSS shared by the user report and the daily report (the look of Transaction ODD v3)."""

from __future__ import annotations

import html

TITLE = "IP Watch"

# risk: (colour, tint, plain name, action)
RISK = {
    "high risk": ("#b3261e", "#fdf1ef", "HIGH RISK", "Review required"),
    "low risk": ("#1c7a4d", "#eef7f1", "LOW RISK", "No action required"),
    "not assessed": ("#3f6fb5", "#e9f0fa", "NOT YET ASSESSED", "To be assessed in the next run"),
}

# Plain words for the reports. The saved answers keep the AI's short values; only what is shown changes here.
PATTERN_LABEL = {
    "travel": "Travel",
    "VPN or proxy": "VPN use",
    "roaming or another person": "Roaming or another person",
    "possible unauthorised access": "Possible unauthorised access",
}
# travel_fit: (shown text, colour class)
FIT_LABEL = {
    "fits": ("Possible", "ok"),
    "roaming possible": ("Not possible unless roaming", "warn"),
    "VPN or server": ("Not applicable: server address", "neutral"),
    "does not fit": ("Not possible", "bad"),
    "one country": ("Not applicable: one country", "neutral"),
}
REASON_LABEL = {  # why job 1 selected the account
    "cloud_or_tor": "Cloud server or anonymity network",
    "shared_brief_ip": "Shared address with many short logins",
    "foreign_ip": "Address outside {home}",
}
# The same, as short tags (the colours match the address tags in the user report).
REASON_TAG = {
    "cloud_or_tor": ("Cloud server or Tor", "red"),
    "shared_brief_ip": ("Shared short logins", "red"),
    "foreign_ip": ("Outside {home}", "amber"),
}


def pattern_label(pattern: str) -> str:
    return PATTERN_LABEL.get(pattern, pattern)


def check_note_text(note: str) -> str:
    """An automatic-check note in words an analyst can act on."""
    if note.startswith("set to high risk by rule:"):
        return "Set to high risk by the review rule (" + note.split(":", 1)[1].strip() + ")."
    if note.startswith("these numbers or times are not in the facts:"):
        found = note.split(":", 1)[1].strip()
        return f"The AI wrote figures that are not in the log ({found}). Verify its answer against the activity below."
    return "The AI's answer did not pass an automatic check: " + note + "."


AMBER, GREY, INK, DETAILS = "#c9a227", "#6b7280", "#1c1f26", "#6d4c9f"
COUNTRY_COLOURS = ["#3d4148", "#0b57d0", "#b3261e", "#c9a227", "#1c7a4d", "#6d4c9f", "#8a6100", "#0f766e"]


def e(value: object) -> str:
    return html.escape("" if value is None else str(value))


def n(value: int | float) -> str:
    return f"{value:,}"


BASE_CSS = """
:root { color-scheme: light; }
body { font-family: "Segoe UI", system-ui, Arial, sans-serif; max-width: 1180px; margin: 32px auto; padding: 0 24px 64px;
  color: #3d4148; line-height: 1.5; background: #f4f3f1; }
h1, h2, h3 { color: #1c1f26; }
h2 { margin: 34px 0 10px; font-size: 19px; }
header { border-bottom: 1px solid #e3e5e9; padding-bottom: 16px; }
header h1 { margin: 0; font-size: 28px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
header .meta { display: flex; flex-wrap: wrap; gap: 8px 32px; margin-top: 10px; font-size: 16px; }
header .meta b { color: #1c1f26; }
.muted { color: #6b7280; }
.badge { font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: .5px; color: #fff;
  background: #3f6fb5; padding: 3px 10px; border-radius: 999px; }
.note { background: #fff4d6; border-left: 4px solid #c9a227; padding: 8px 14px; border-radius: 6px; margin: 12px 0;
  color: #1c1f26; font-size: 14px; }
.info { background: #e9f0fa; border-left: 4px solid #3f6fb5; padding: 8px 14px; border-radius: 6px; margin: 12px 0;
  color: #1c1f26; font-size: 14px; }
.panel { background: #fff; border: 1px solid #e3e5e9; border-radius: 10px; padding: 16px 20px; color: #1c1f26; }
.panel h3 { margin: 0 0 8px; font-size: 12px; text-transform: uppercase; letter-spacing: .5px; color: #6b7280; }
.tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-top: 14px; }
.tile { background: #fff; border: 1px solid #e3e5e9; border-radius: 8px; padding: 12px 16px; border-top: 4px solid; }
.tile .num { font-size: 26px; font-weight: 700; color: #1c1f26; font-variant-numeric: tabular-nums; }
.tile .lbl { font-size: 12px; text-transform: uppercase; letter-spacing: .4px; color: #6b7280; }
.tile .sub { font-size: 12.5px; color: #4b5059; margin-top: 4px; }
.tbl { border: 1px solid #e3e5e9; border-radius: 8px; overflow-x: auto; background: #fff; }
table { width: 100%; border-collapse: collapse; font-size: 13.5px; font-variant-numeric: tabular-nums; }
th { position: sticky; top: 0; z-index: 1; text-align: right; font-size: 12px; font-weight: 700; color: #1c1f26;
  background: #f7f7f5; padding: 8px 12px; border-bottom: 2px solid #e3e5e9; }
td { text-align: right; padding: 7px 12px; border-bottom: 1px solid #eeeeeb; color: #1c1f26; white-space: nowrap; }
th.l, td.l { text-align: left; }
tr:last-child td { border-bottom: 0; }
.tag { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .3px; padding: 1px 8px; border-radius: 4px;
  margin: 1px 4px 1px 0; }
.tag.red { color: #fff; background: #b3261e; }
.tag.amber { color: #5c4300; background: #f6e3a1; }
.mono { font-family: Consolas, "Courier New", monospace; font-size: 13px; }
footer { margin-top: 30px; padding-top: 10px; border-top: 1px solid #e3e5e9; font-size: 13px; color: #3d4148; }
h2 { margin: 28px 0 10px; font-size: 18px; }
.part { display: flex; align-items: center; gap: 12px; margin: 26px 0 10px; font-size: 13px; font-weight: 800;
  letter-spacing: .8px; text-transform: uppercase; color: #1c1f26; }
.part::after { content: ""; flex: 1; height: 2px; background: #e3e5e9; }
.tiles .tile { padding: 10px 16px; }
.tile .num { font-size: 24px; }
.tile .lbl { font-size: 13.5px; font-weight: 700; color: #1c1f26; text-transform: none; letter-spacing: 0; }
.tile .sub { font-size: 13.5px; color: #3d4148; margin-top: 0; }
.tbl.scroll { max-height: 380px; overflow-y: auto; }
td.wrap { white-space: normal; }
tr.hit td { background: #fff8e6; }
tr.hit td:first-child { box-shadow: inset 4px 0 0 #c9a227; }
tr.more td { text-align: center; font-weight: 600; background: #fafaf8; }
"""
