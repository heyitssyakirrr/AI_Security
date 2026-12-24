"""Job 2: AI analysis.

For each chosen account (riskiest first): send the card to the LLM, check the answer (retry once), and write the
user report. Safe to stop and re-run: accounts already done are skipped; accounts the AI could not assess are retried.

Run:  uv run python -m jobs.job2_analyse_users [--window YYYYMMDD_HHMM] [--limit N] [--sample N] [--users FILE]
                                               [--redo]
Out:  OUTPUT_ROOT/window=.../job2/users/<user_id>.json + .html, job2_progress.json,
      job2_summary.json (only when the whole queue is done)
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
    parser.add_argument("--limit", type=int, help="only the first N accounts, riskiest first (a quick test)")
    parser.add_argument("--sample", type=int, help="a random N accounts instead (a fair quality test)")
    parser.add_argument("--users", help="a file with one account ID per line: only these (a fixed test set)")
    parser.add_argument("--redo", action="store_true", help="analyse accounts again even if already done")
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

        queue = [json.loads(line) for line in open(job1 / "cards.jsonl", encoding="utf-8")]
        whole = len(queue)
        if args.users:
            wanted = {line.strip() for line in open(args.users, encoding="utf-8") if line.strip()}
            queue = [c for c in queue if c["user_id"] in wanted]
            log.info("Test set: %d of %d listed accounts are in this window's queue", len(queue), len(wanted))
        if args.sample:
            queue = random.Random(2026).sample(queue, min(args.sample, len(queue)))
        limit = args.limit or s.user_limit or None
        if limit:
            queue = queue[:limit]
        full_queue = len(queue) == whole
        users_dir.mkdir(parents=True, exist_ok=True)
        (job2 / "job2_summary.json").unlink(missing_ok=True)  # rewritten only when the whole queue is done
        done_ids = (
            set()
            if args.redo
            else {
                c["user_id"]
                for c in queue
                if runs.verdict_for(
                    users_dir,
                    c["user_id"],
                    c["card"],
                    prompt_version=verdict.PROMPT_VERSION,
                    model=s.llm_model,
                    retry_failed=True,
                )
            }
        )
        todo = [c for c in queue if c["user_id"] not in done_ids]
        log.info(
            "Window %s: %d accounts in the queue%s, %d already done, %d to analyse",
            folder.name,
            len(queue),
            "" if full_queue else f" (a part of {whole})",
            len(queue) - len(todo),
            len(todo),
        )
        if not todo:
            run.status = "OK"
            write_progress(job2, queue, done_ids, 0, time.monotonic(), final=full_queue)
            return

        con = facts.connect()
        pq = lambda n: runs.parquet_sql(job1 / n)  # noqa: E731
        all_facts = cards.load_facts(con, pq("chosen_users.parquet"), pq("chosen_ips.parquet"), pq("stretches.parquet"))
        con.close()

        client = LlmClient(s)
        try:
            client.ping()
        except LlmError as error:
            raise SystemExit(f"The LLM is not answering: {error}") from error
        log.info("LLM %s at %s answers; %d calls at a time", s.llm_model, s.chat_url, s.llm_concurrency)

        cutoff = stop_time(s, datetime.now())
        if cutoff:
            log.info("Cutoff: no new account starts after %s", cutoff.strftime("%Y-%m-%d %H:%M"))
        lock = threading.Lock()
        counts = {"done": 0, "high risk": 0, "low risk": 0, "not assessed": 0}
        started = time.monotonic()

        def one(item: dict) -> str:
            v = verdict.analyse(client, item["card"], max_tokens=s.llm_max_tokens)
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
            page = render_user_report(
                all_facts[item["user_id"]],
                result,
                window,
                s.home_country,
                summary1.get("ip_database", {}),
                s.brief_touch_rows,
            )
            name = runs.user_file(item["user_id"])
            runs.write_text(users_dir / f"{name}.html", page)
            runs.write_json(users_dir / f"{name}.json", result)  # written last: marks the account done
            if v.status != "ai_failed":
                with lock:
                    done_ids.add(item["user_id"])
            return v.risk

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
                            rate = counts["done"] / max(time.monotonic() - started, 1e-6)
                            left = (len(todo) - counts["done"]) / rate if rate else 0
                            log.info(
                                "Done %d of %d (high risk %d, low risk %d, not assessed %d); %.2f accounts/s; "
                                "about %.0f min left",
                                counts["done"],
                                len(todo),
                                counts["high risk"],
                                counts["low risk"],
                                counts["not assessed"],
                                rate,
                                left / 60,
                            )
                            write_progress(job2, queue, done_ids, counts["done"], started)
        final = write_progress(job2, queue, done_ids, counts["done"], started, final=full_queue and not stopped)
        if stopped:
            log.warning("Cutoff reached: %d accounts not analysed yet; run job 2 again to continue", final["not_done"])
            run.status = "STOPPED"
        if counts["not assessed"]:
            log.warning(
                "%d accounts could not be assessed by the AI; run job 2 again to retry them", counts["not assessed"]
            )


def write_progress(
    job2: Path, queue: list[dict], done_ids: set[str], done_now: int, started: float, final: bool = False
) -> dict:
    """job2_progress.json always; job2_summary.json too when the whole queue is done (a real "finished")."""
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
    runs.write_json(job2 / "job2_progress.json", info)
    if info["finished"]:
        runs.write_json(job2 / "job2_summary.json", info)
    return info


if __name__ == "__main__":
    main()
