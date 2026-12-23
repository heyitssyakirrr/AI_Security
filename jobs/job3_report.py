"""Job 3: report.

The results file (one row per chosen user) and the daily report. Run with --progress while job 2 is still
running (an in-progress report), and without it after job 2 has finished (the final report).

Run:  uv run python -m jobs.job3_report [--window YYYYMMDD_HHMM] [--progress]
Out:  OUTPUT_ROOT/window=.../job3/  results.csv, results.parquet, high_risk_users.csv,
      daily_report.html (or daily_report_in_progress.html)
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime

from app import cards, facts, runs
from app.config import load_settings
from app.reports.daily_report import render_daily_report

COLUMNS = [
    "user_id",
    "risk",
    "summary",
    "evidence",
    "why_not_the_other",
    "suggested_check",
    "chosen_because",
    "events",
    "ips",
    "countries",
    "owners",
    "status",
    "check_note",
    "thinking_used",
    "retries",
    "user_report",
]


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
        cards.configure(s.home_mobile_owners, s.hosting_owners)
        con = facts.connect()
        pq = lambda n: f"read_parquet('{(job1 / n).as_posix()}')"  # noqa: E731
        users = cards.load_facts(con, pq("chosen_users.parquet"), pq("chosen_ips.parquet"), pq("stretches.parquet"))

        card_of = {}
        for line in open(job1 / "cards.jsonl", encoding="utf-8"):
            item = json.loads(line)
            card_of[item["user_id"]] = item["card"]
        rows, results = [], []
        health = {"calls": 0, "seconds": 0.0, "retries": 0, "thinking": 0, "done": 0}
        for user_id, f in users.items():
            v = runs.verdict_for(job2 / "users", user_id, card_of.get(user_id, ""))
            name = runs.user_file(user_id)
            unusual = [
                ip for ip in f.ips if (ip["country"] or "??") != s.home_country or cards.is_hosting(ip) or ip["tor"]
            ]
            row = {
                "user_id": user_id,
                "priority": f.priority,
                "reasons": f.reasons,
                "countries": f.countries,
                "foreign_owners": sorted({ip["owner"] for ip in unusual if ip["owner"]}),
                "risk": v["risk"] if v else "not finished",
                "summary": v["summary"] if v else "",
                "evidence": v["evidence"] if v else [],
                "status": v["status"] if v else "not_finished",
                "check_note": v["check_note"] if v else [],
                "report": f"../job2/users/{name}.html" if v else "",
            }
            rows.append(row)
            if v:
                health["done"] += 1
                health["calls"] += v["calls"]
                health["seconds"] += v["seconds"]
                health["retries"] += v["retries"]
                health["thinking"] += bool(v["thinking_used"])
            results.append(
                {
                    "user_id": user_id,
                    "risk": row["risk"],
                    "summary": row["summary"],
                    "evidence": " | ".join(row["evidence"]),
                    "why_not_the_other": v["why_not_the_other"] if v else "",
                    "suggested_check": v["suggested_check"] if v else "",
                    "chosen_because": ";".join(f.reasons),
                    "events": f.events,
                    "ips": f.ip_count,
                    "countries": ";".join(f.countries),
                    "owners": "; ".join(sorted({ip["owner"] for ip in f.ips if ip["owner"]}))[:500],
                    "status": row["status"],
                    "check_note": " | ".join(row["check_note"]),
                    "thinking_used": bool(v and v["thinking_used"]),
                    "retries": v["retries"] if v else 0,
                    "user_report": str((job2 / "users" / f"{name}.html").resolve()) if v else "",
                }
            )
        health["avg_seconds"] = health["seconds"] / health["done"] if health["done"] else 0.0

        rank = {"high risk": 0, "unsure": 1, "low risk": 2, "not finished": 3}
        results.sort(key=lambda r: (rank[r["risk"]], r["user_id"]))
        job3.mkdir(parents=True, exist_ok=True)
        write_csv(job3 / "results.csv", results)
        write_csv(job3 / "high_risk_users.csv", [r for r in results if r["risk"] == "high risk"])
        con.execute(
            f"COPY (SELECT * FROM read_csv('{(job3 / 'results.csv').as_posix()}', header = true, "
            f"all_varchar = true)) TO '{(job3 / 'results.parquet').as_posix()}' (FORMAT parquet)"
        )
        con.close()

        not_done = sum(r["risk"] == "not finished" for r in rows)
        in_progress = args.progress and not_done > 0
        page = render_daily_report(window, folder.name, summary1, rows, in_progress, summary1.get("ip_database", {}))
        name = "daily_report_in_progress.html" if in_progress else "daily_report.html"
        runs.write_text(job3 / name, page)
        if not in_progress:
            (job3 / "daily_report_in_progress.html").unlink(missing_ok=True)
        counts = {k: sum(r["risk"] == k for r in rows) for k in rank}
        runs.write_json(
            job3 / "job3_summary.json",
            {"report": name, "chosen_users": len(rows), **counts, "ai": health, "finished_at": datetime.now()},
        )
        log.info(
            "Report %s: %d chosen users; high risk %d, unsure %d, low risk %d, not finished %d",
            name,
            len(rows),
            counts["high risk"],
            counts["unsure"],
            counts["low risk"],
            counts["not finished"],
        )
        if not_done and not args.progress:
            log.warning("%d users are not finished: run job 2 again, then job 3", not_done)


def write_csv(path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".csv.tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as out:  # utf-8-sig: Excel shows the text correctly
        writer = csv.DictWriter(out, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


if __name__ == "__main__":
    main()
