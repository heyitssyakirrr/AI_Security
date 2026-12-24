"""Job 3: report.

The results file (one row per selected account) and the daily report. Run with --progress while job 2 is still
running (an in-progress report). Without it, the daily report is labelled "Partial" if any account is not assessed.

Run:  uv run python -m jobs.job3_report [--window YYYYMMDD_HHMM] [--progress]
Out:  OUTPUT_ROOT/window=.../job3/  results.csv, results.parquet, high_risk_accounts.csv,
      daily_report.html (or daily_report_in_progress.html), job3_summary.json
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime

from app import cards, facts, runs, verdict
from app.config import load_settings
from app.reports.daily_report import render_daily_report

COLUMNS = [
    "user_id",
    "risk",
    "pattern",
    "summary",
    "evidence",
    "reason",
    "travel_fit",
    "travel_check",
    "selected_because",
    "events",
    "ips",
    "countries",
    "owners",
    "status",
    "check_note",
    "user_report",
]
SHARED_COLS = ["ip", "country", "asn", "owner", "users", "brief_users", "brief_first", "brief_last"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Job 3: report")
    parser.add_argument("--window", help="window to report (default: the last one job 1 prepared)")
    parser.add_argument("--progress", action="store_true", help="an in-progress report while job 2 runs")
    args = parser.parse_args()
    s = load_settings()
    folder = runs.window_dir(s.output_root, args.window)
    job1, job2, job3 = folder / "job1", folder / "job2", folder / "job3"
    log = runs.start_logging("job3", folder)
    with runs.JobRun(log, "job3"):
        if not (job1 / "READY").exists():
            raise SystemExit(f"Job 1 has not finished for {folder.name}")
        summary1 = runs.read_json(job1 / "job1_summary.json")
        window = (datetime.fromisoformat(summary1["window_start"]), datetime.fromisoformat(summary1["window_end"]))
        con = facts.connect()
        pq = lambda n: runs.parquet_sql(job1 / n)  # noqa: E731
        users = cards.load_facts(con, pq("chosen_users.parquet"), pq("chosen_ips.parquet"), pq("stretches.parquet"))

        card_of = {}
        for line in open(job1 / "cards.jsonl", encoding="utf-8"):
            item = json.loads(line)
            card_of[item["user_id"]] = item["card"]
        rows, results = [], []
        ai = {"calls": 0, "seconds": 0.0, "retries": 0, "done": 0}
        older = 0  # answers from another prompt version or model than the current settings
        for user_id, f in users.items():
            # Report what job 2 saved for this card. Job 2 decides what to ask again after a prompt or model change;
            # job 3 only counts answers from another prompt or model, so a mixed report is visible in the log.
            v = runs.verdict_for(job2 / "users", user_id, card_of.get(user_id, ""))
            if v and (v.get("prompt_version"), v.get("model")) != (verdict.PROMPT_VERSION, s.llm_model):
                older += 1
            assessed = bool(v) and v.get("status") != "ai_failed"
            name = runs.user_file(user_id)
            unusual = [
                ip
                for ip in f.ips
                if (ip["country"] or "??") != s.home_country or ip["cloud"] or ip["tor"] or ip["shared_brief"]
            ]
            row = {
                "user_id": user_id,
                "priority": f.priority,
                "reasons": f.reasons,
                "countries": f.countries,
                "foreign_owners": sorted({ip["owner"] for ip in unusual if ip["owner"]}),
                "risk": v["risk"] if assessed else "not assessed",
                "pattern": v.get("pattern", "") if assessed else "",
                "summary": v["summary"] if assessed else "",
                "status": v["status"] if v else "not_finished",
                "check_note": v["check_note"] if v else [],
                "report": f"../job2/users/{name}.html" if v else "",
            }
            rows.append(row)
            if v:
                ai["done"] += 1
                ai["calls"] += v["calls"]
                ai["seconds"] += v["seconds"]
                ai["retries"] += v["retries"]
            results.append(
                {
                    "user_id": user_id,
                    "risk": row["risk"],
                    "pattern": row["pattern"],
                    "summary": row["summary"],
                    "evidence": " | ".join(v["evidence"]) if assessed else "",
                    "reason": v["reason"] if assessed else "",
                    "travel_fit": v.get("travel_fit", "") if assessed else "",
                    "travel_check": v.get("travel_check", "") if assessed else "",
                    "selected_because": ";".join(f.reasons),
                    "events": f.events,
                    "ips": f.ip_count,
                    "countries": ";".join(f.countries),
                    "owners": "; ".join(sorted({ip["owner"] for ip in f.ips if ip["owner"]}))[:500],
                    "status": row["status"],
                    "check_note": " | ".join(row["check_note"]),
                    "user_report": f"../job2/users/{name}.html" if v else "",
                }
            )
        ai["avg_seconds"] = ai["seconds"] / ai["done"] if ai["done"] else 0.0

        shared_ips = [
            dict(zip(SHARED_COLS, r, strict=True))
            for r in con.execute(
                f"SELECT {', '.join(SHARED_COLS)} FROM {pq('ip_lookup.parquet')} WHERE shared_brief "
                "ORDER BY brief_users DESC, ip"
            ).fetchall()
        ]
        accounts: dict[str, list[str]] = {}
        for ip, user_id in con.execute(
            f"SELECT ip, user_id FROM {pq('chosen_ips.parquet')} WHERE shared_brief ORDER BY ip, user_id"
        ).fetchall():
            accounts.setdefault(ip, []).append(user_id)
        for ip in shared_ips:
            ip["accounts"] = accounts.get(ip["ip"], [])

        rank = {"high risk": 0, "low risk": 1, "not assessed": 2}
        results.sort(key=lambda r: (rank.get(r["risk"], 9), r["user_id"]))
        job3.mkdir(parents=True, exist_ok=True)
        write_csv(job3 / "results.csv", results)
        write_csv(job3 / "high_risk_accounts.csv", [r for r in results if r["risk"] == "high risk"])
        con.execute(
            f"COPY (SELECT * FROM read_csv({runs.sql_path(job3 / 'results.csv')}, header = true, "
            f"all_varchar = true)) TO {runs.sql_path(job3 / 'results.parquet')} (FORMAT parquet)"
        )
        con.close()

        not_done = sum(r["risk"] == "not assessed" for r in rows)
        in_progress = args.progress and not_done > 0
        page = render_daily_report(
            window,
            summary1,
            rows,
            shared_ips,
            in_progress,
            summary1.get("ip_database", {}),
            s.home_country,
            s.brief_touch_rows,
        )
        name = "daily_report_in_progress.html" if in_progress else "daily_report.html"
        runs.write_text(job3 / name, page)
        if not in_progress:
            (job3 / "daily_report_in_progress.html").unlink(missing_ok=True)
        counts = {k: sum(r["risk"] == k for r in rows) for k in rank}
        runs.write_json(
            job3 / "job3_summary.json",
            {
                "report": name,
                "partial": not_done > 0,
                "selected_accounts": len(rows),
                **counts,
                "shared_ips": len(shared_ips),
                "ai": ai,
                "finished_at": datetime.now(),
            },
        )
        log.info(
            "Report %s: %d selected accounts; high risk %d, low risk %d, not assessed %d; %d IPs used briefly by many",
            name,
            len(rows),
            counts["high risk"],
            counts["low risk"],
            counts["not assessed"],
            len(shared_ips),
        )
        if not_done and not args.progress:
            log.warning("%d accounts are not assessed: run job 2 again, then job 3 (report labelled Partial)", not_done)
        if older:
            log.warning(
                "%d answers come from another prompt version or model than %s / %s: run job 2 again to update them",
                older,
                verdict.PROMPT_VERSION,
                s.llm_model,
            )


def write_csv(path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".csv.tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as out:  # utf-8-sig: Excel shows the text correctly
        writer = csv.DictWriter(out, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


if __name__ == "__main__":
    main()
