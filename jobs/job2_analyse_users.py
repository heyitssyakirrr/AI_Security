"""Job 2: AI analysis.

For each chosen user (riskiest first): send the card to the LLM, check the answer (retry once), give "unsure"
a second look with thinking on, and write the user report. Safe to stop and re-run: users already done are skipped.

Run:  uv run python -m jobs.job2_analyse_users [--window YYYYMMDD_HHMM] [--limit N] [--sample N] [--redo]
Out:  OUTPUT_ROOT/window=.../job2/users/<user_id>.json + .html, job2_progress.json, job2_summary.json
"""

from __future__ import annotations

import argparse
import json
import random
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from pathlib import Path

from app import cards, facts, runs, verdict
from app.config import Settings, load_settings
from app.llm_client import LlmClient, LlmError
from app.reports.user_report import render_user_report


def stop_time(s: Settings, started: datetime) -> datetime | None:
    """JOB2_STOP_AT (HH:MM) as the next such moment after the job started; None = no cutoff."""
    if not s.job2_stop_at:
        return None
    hour, minute = (int(x) for x in s.job2_stop_at.split(":"))
    at = started.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return at if at > started else at + timedelta(days=1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Job 2: AI analysis")
    parser.add_argument("--window", help="window to analyse (default: the last one job 1 prepared)")
    parser.add_argument("--limit", type=int, help="only the first N users, riskiest first (a quick test)")
    parser.add_argument("--sample", type=int, help="a random N users instead (a fair quality test)")
    parser.add_argument("--redo", action="store_true", help="analyse users again even if already done")
    args = parser.parse_args()
    s = load_settings()
    folder = runs.window_dir(s.output_root, args.window)
    job1, job2 = folder / "job1", folder / "job2"
    users_dir = job2 / "users"
    log = runs.start_logging("job2", folder)
    with runs.JobRun(log, "job2") as run:
        if not (job1 / "READY").exists():
            raise SystemExit(f"Job 1 has not finished for {folder.name}")
        summary1 = runs.read_json(job1 / "job1_summary.json")
        window = (datetime.fromisoformat(summary1["window_start"]), datetime.fromisoformat(summary1["window_end"]))
        cards.configure(s.home_mobile_owners, s.hosting_owners)

        queue = [json.loads(line) for line in open(job1 / "cards.jsonl", encoding="utf-8")]
        if args.sample:
            queue = random.Random(2026).sample(queue, min(args.sample, len(queue)))
        limit = args.limit or s.user_limit or None
        if limit:
            queue = queue[:limit]
        users_dir.mkdir(parents=True, exist_ok=True)
        done_ids = (
            set()
            if args.redo
            else {
                c["user_id"]
                for c in queue
                if runs.verdict_for(users_dir, c["user_id"], c["card"], retry_failed=True)
            }
        )
        todo = [c for c in queue if c["user_id"] not in done_ids]
        log.info(
            "Window %s: %d chosen users in the queue, %d already done, %d to analyse",
            folder.name,
            len(queue),
            len(queue) - len(todo),
            len(todo),
        )
        if not todo:
            run.status = "OK"
            write_progress(job2, queue, done_ids, done_now=0, started=time.monotonic(), final=True)
            return

        con = facts.connect()
        pq = lambda n: f"read_parquet('{(job1 / n).as_posix()}')"  # noqa: E731
        all_facts = cards.load_facts(con, pq("chosen_users.parquet"), pq("chosen_ips.parquet"), pq("stretches.parquet"))
        con.close()

        client = LlmClient(s)
        try:
            client.ping()
        except LlmError as error:
            raise SystemExit(f"The LLM is not answering: {error}") from error
        log.info(
            "LLM %s at %s answers; %d calls at a time; second look with thinking: %s",
            s.llm_model,
            s.chat_url,
            s.llm_concurrency,
            s.llm_think_second_look,
        )

        cutoff = stop_time(s, datetime.now())
        if cutoff:
            log.info("Cutoff: no new user starts after %s", cutoff.strftime("%Y-%m-%d %H:%M"))
        lock = threading.Lock()
        counts = {"done": 0, "failed": 0, "high risk": 0, "unsure": 0, "low risk": 0}
        started = time.monotonic()

        def one(item: dict) -> str:
            v = verdict.analyse(
                client,
                item["card"],
                max_tokens=s.llm_max_tokens,
                think_second_look=s.llm_think_second_look,
                think_max_tokens=s.llm_think_max_tokens,
            )
            result = {
                "user_id": item["user_id"],
                "window": folder.name,
                "reasons": item["reasons"],
                "priority": item["priority"],
                "card_sha": runs.card_sha(item["card"]),
                **v.as_dict(),
                "model": s.llm_model,
                "prompt_version": verdict.PROMPT_VERSION,
                "analysed_at": datetime.now().isoformat(),
            }
            f = all_facts[item["user_id"]]
            page = render_user_report(
                f,
                result,
                item["card"],
                window,
                folder.name,
                s.home_country,
                s.llm_model,
                verdict.PROMPT_VERSION,
                summary1.get("ip_database", {}),
                s.brief_touch_rows,
                s.shared_ip_min_users,
            )
            name = runs.user_file(item["user_id"])
            runs.write_text(users_dir / f"{name}.html", page)
            runs.write_json(users_dir / f"{name}.json", result)  # written last: marks the user done
            with lock:
                done_ids.add(item["user_id"])
            return v.risk if v.status != "ai_failed" else "failed"

        stopped = False
        pending = iter(todo)
        with ThreadPoolExecutor(max_workers=s.llm_concurrency) as pool:
            running = set()
            while True:
                while len(running) < s.llm_concurrency and not stopped:
                    if cutoff and datetime.now() >= cutoff:
                        stopped = True
                        break
                    item = next(pending, None)
                    if item is None:
                        break
                    running.add(pool.submit(one, item))
                if not running:
                    break
                finished, running = wait(running, return_when=FIRST_COMPLETED)
                for fut in finished:
                    outcome = fut.result()  # a bug in our code stops the job (logged by JobRun)
                    with lock:
                        counts["done"] += 1
                        counts[outcome] += 1
                        if counts["done"] % 25 == 0 or counts["done"] == len(todo):
                            rate = counts["done"] / (time.monotonic() - started)
                            left = (len(todo) - counts["done"]) / rate if rate else 0
                            log.info(
                                "Done %d of %d (high risk %d, unsure %d, low risk %d, failed %d); %.2f users/s; "
                                "about %.0f min left",
                                counts["done"],
                                len(todo),
                                counts["high risk"],
                                counts["unsure"],
                                counts["low risk"],
                                counts["failed"],
                                rate,
                                left / 60,
                            )
                            write_progress(job2, queue, done_ids, counts["done"], started)
        final = write_progress(job2, queue, done_ids, counts["done"], started, final=not stopped)
        if stopped:
            log.warning("Cutoff reached: %d users not analysed yet; run job 2 again to continue", final["not_done"])
            run.status = "STOPPED"
        if counts["failed"]:
            log.warning(
                "%d users could not be analysed by the AI (shown as unsure, marked 'not assessed')", counts["failed"]
            )


def write_progress(
    job2: Path, queue: list[dict], done_ids: set[str], done_now: int, started: float, final: bool = False
) -> dict:
    done = [c["user_id"] for c in queue if c["user_id"] in done_ids]
    info = {
        "queue": len(queue),
        "done": len(done),
        "not_done": len(queue) - len(done),
        "done_this_run": done_now,
        "seconds_this_run": round(time.monotonic() - started, 1),
        "finished": final and len(done) == len(queue),
        "updated_at": datetime.now().isoformat(),
    }
    runs.write_json(job2 / ("job2_summary.json" if final else "job2_progress.json"), info)
    return info


if __name__ == "__main__":
    main()
