"""Job 1: prepare data.

Refresh the IP database if it is old, read the window's log, look up each distinct IP, count the facts,
choose the users the LLM checks, and write one card per chosen user.

Run:  uv run python -m jobs.job1_prepare [--input FILE]
Out:  OUTPUT_ROOT/window=YYYYMMDD_HHMM/job1/  chosen_users.parquet, chosen_ips.parquet, stretches.parquet,
      ip_lookup.parquet, cards.jsonl, job1_summary.json, READY
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta
from pathlib import Path

from app import cards, facts, ip_lookup, runs
from app.config import load_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Job 1: prepare data")
    parser.add_argument("--input", help="the log file (Parquet or CSV); default IPW_INPUT_FILE")
    args = parser.parse_args()
    s = load_settings()
    source = facts.Source(Path(args.input) if args.input else s.input_file, s.time_column, s.user_column, s.ip_column)
    if not source.path.exists():
        raise SystemExit(f"Input file not found: {source.path}")

    s.output_root.mkdir(parents=True, exist_ok=True)
    log = runs.start_logging("job1", s.output_root)  # OUTPUT_ROOT/logs: the window is not known yet
    with runs.JobRun(log, "job1") as run:
        manifest = ip_lookup.refresh_if_old(
            s.reference_dir,
            s.ip_db_max_age_days,
            s.ip_db_url_template,
            s.cloud_range_urls,
            s.tor_list_url,
            s.download_timeout_seconds,
        )
        con = facts.connect()
        counts = facts.load_and_lookup(con, source, s.reference_dir)
        if not counts["rows"]:
            raise SystemExit("The input file has no usable rows")
        start = counts["first_event"].replace(minute=0, second=0, microsecond=0)
        end = counts["last_event"]
        name = runs.window_name(start)
        folder = s.output_root / name
        job1 = folder / "job1"
        (job1 / "READY").unlink(missing_ok=True)
        log.info(
            "Window %s: %d rows, %d users, %d distinct IPs (%d not found in the IP database, %.1f%%)",
            name,
            counts["rows"],
            counts["users"],
            counts["distinct_ips"],
            counts["ips_not_found"],
            100 * counts["ip_not_found_share"],
        )
        if counts["ip_not_found_share"] > 0.05:
            log.warning("More than 5%% of IPs were not found: is the IP database old, or the IP column wrong?")
        if counts["rows_skipped_share"] > 0.01:
            log.warning(
                "%d rows (%.1f%%) were skipped: an empty or invalid time, account or IP. Check the input file.",
                counts["rows_skipped"],
                100 * counts["rows_skipped_share"],
            )

        reasons = facts.choose(con, s)
        facts.card_tables(con, s)
        facts.export(con, job1)
        chosen = con.execute("SELECT count(*) FROM chosen").fetchone()[0]
        log.info(
            "Chosen for the LLM: %d users (%.1f%%); by reason: %s",
            chosen,
            100 * chosen / counts["users"],
            ", ".join(f"{k} {v}" for k, v in reasons.items()),
        )

        pq = lambda n: runs.parquet_sql(job1 / n)  # noqa: E731
        users = cards.load_facts(con, pq("chosen_users.parquet"), pq("chosen_ips.parquet"), pq("stretches.parquet"))
        window = (start, max(end, start + timedelta(minutes=1)))
        tokens = 0
        with open(job1 / "cards.jsonl.tmp", "w", encoding="utf-8") as out:
            # Riskiest first: a Tor, cloud or shared-briefly IP, then the accounts with the most countries.
            for f in sorted(users.values(), key=lambda f: (-f.priority, -len(f.countries), f.user_id)):
                text = cards.build_card(
                    f, window, s.home_country, s.brief_touch_rows, s.card_max_ips, s.card_max_stretches
                )
                tokens += len(text) // 4
                out.write(
                    json.dumps(
                        {"user_id": f.user_id, "priority": f.priority, "reasons": f.reasons, "card": text},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        (job1 / "cards.jsonl.tmp").replace(job1 / "cards.jsonl")
        con.close()

        runs.write_json(
            job1 / "job1_summary.json",
            {
                "window": name,
                "window_start": start,
                "window_end": end,
                "input_file": str(source.path),
                **{k: v for k, v in counts.items() if k not in ("first_event", "last_event")},
                "first_event": counts["first_event"],
                "last_event": counts["last_event"],
                "chosen_users": chosen,
                "chosen_by_reason": reasons,
                "average_card_tokens": round(tokens / max(chosen, 1)),
                "ip_database": manifest,
                "settings": {
                    "home_country": s.home_country,
                    "brief_touch_rows": s.brief_touch_rows,
                    "shared_ip_min_users": s.shared_ip_min_users,
                    "shared_ip_min_brief_share": s.shared_ip_min_brief_share,
                },
                "finished_at": datetime.now(),
            },
        )
        runs.write_text(job1 / "READY", name + "\n")
        runs.write_text(s.output_root / runs.LATEST, name + "\n")
        log.info("Cards written: %d (about %d tokens each)", chosen, tokens // max(chosen, 1))
        run.status = "OK"


if __name__ == "__main__":
    main()
