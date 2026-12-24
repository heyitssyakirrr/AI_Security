"""Rebuild the user reports (HTML) from the saved AI answers, without asking the AI again.

Run:  uv run python tools/render_user_reports.py [--window YYYYMMDD_HHMM] [--users mock/test_set.txt] [--out DIR]
Use after a change to the report layout or wording. Only accounts with a saved answer for their current card are
rebuilt. With --out, the pages go to that folder instead of replacing the ones in job2/users.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import cards, facts, runs  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.reports.user_report import render_user_report  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--window")
    parser.add_argument("--users", help="only the accounts listed in this file (one ID per line)")
    parser.add_argument("--out", help="write the pages here instead of job2/users")
    args = parser.parse_args()
    s = load_settings()
    folder = runs.window_dir(s.output_root, args.window)
    job1, users_dir = folder / "job1", folder / "job2" / "users"
    summary1 = runs.read_json(job1 / "job1_summary.json")
    window = (datetime.fromisoformat(summary1["window_start"]), datetime.fromisoformat(summary1["window_end"]))
    queue = [json.loads(line) for line in open(job1 / "cards.jsonl", encoding="utf-8")]
    if args.users:
        wanted = {line.strip() for line in open(args.users, encoding="utf-8") if line.strip()}
        queue = [c for c in queue if c["user_id"] in wanted]
    out = Path(args.out) if args.out else users_dir
    out.mkdir(parents=True, exist_ok=True)

    con = facts.connect()
    pq = lambda n: runs.parquet_sql(job1 / n)  # noqa: E731
    all_facts = cards.load_facts(con, pq("chosen_users.parquet"), pq("chosen_ips.parquet"), pq("stretches.parquet"))
    con.close()
    written = 0
    for item in queue:
        v = runs.verdict_for(users_dir, item["user_id"], item["card"])
        if not v:
            continue
        page = render_user_report(
            all_facts[item["user_id"]], v, window, s.home_country, summary1.get("ip_database", {}), s.brief_touch_rows
        )
        runs.write_text(out / f"{runs.user_file(item['user_id'])}.html", page)
        written += 1
    print(f"{written} user reports written to {out}")


if __name__ == "__main__":
    main()
