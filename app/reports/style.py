"""Colours and CSS shared by the user report and the daily report (the look of Transaction ODD v3)."""

from __future__ import annotations

import html

TITLE = "IP Watch"

# risk: (colour, tint, plain name, review pill)
RISK = {
    "high risk": ("#b3261e", "#fdf1ef", "HIGH RISK", "Review first"),
    "unsure": ("#8a6100", "#fdf6e3", "UNSURE", "Review"),
    "low risk": ("#1c7a4d", "#eef7f1", "LOW RISK", "No action needed"),
    "not finished": ("#3f6fb5", "#e9f0fa", "NOT FINISHED", "Waiting for AI"),
}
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
th { text-align: right; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .4px; color: var(--h, #3d4148);
  background: var(--ht, #f7f7f5); padding: 8px 12px; border-bottom: 2px solid var(--hb, #e3e5e9); }
td { text-align: right; padding: 7px 12px; border-bottom: 1px solid #eeeeeb; color: #1c1f26; white-space: nowrap; }
th.l, td.l { text-align: left; }
td.wrap { white-space: normal; }
tr:last-child td { border-bottom: 0; }
tr.hit td { background: #fff4d6; font-weight: 600; }
tr.hit td:first-child { box-shadow: inset 4px 0 0 #c9a227; }
.tag { display: inline-block; font-size: 11px; font-weight: 700; letter-spacing: .3px; padding: 1px 8px; border-radius: 4px;
  margin: 1px 4px 1px 0; }
.tag.cloud { color: #fff; background: #b3261e; }
.tag.tor { color: #fff; background: #1c1f26; }
.tag.shared { color: #7a5500; background: #fdf6e3; border: 1px solid #c9a227; }
.tag.foreign { color: #0b57d0; background: #e9f0fa; }
.tag.reason { color: #3d4148; background: #ecebe8; }
.mono { font-family: Consolas, "Courier New", monospace; font-size: 13px; }
footer { margin-top: 36px; padding-top: 12px; border-top: 1px solid #e3e5e9; font-size: 12.5px; color: #6b7280; }
"""
