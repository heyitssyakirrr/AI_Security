"""Score a window's results against the mock ground truth (mock data only: real logs have no ground truth).

Run:  uv run python tools/evaluate.py [--window YYYYMMDD_HHMM] [--truth mock/ground_truth_users.csv]
                                     [--users mock/test_set.txt]
Shows, per kind of account: how many were chosen by job 1, analysed by job 2 (with the current prompt), and what
risk they got. With --users, only the accounts in that file (the fixed test set).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import runs, verdict  # noqa: E402
from app.config import load_settings  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--window")
    parser.add_argument("--truth", default="mock/ground_truth_users.csv")
    parser.add_argument("--users", help="only the accounts listed in this file (one ID per line)")
    args = parser.parse_args()
    s = load_settings()
    folder = runs.window_dir(s.output_root, args.window)
    truth = Path(args.truth)
    if not truth.is_absolute():
        truth = Path(__file__).resolve().parent.parent / truth
    users = folder / "job2" / "users"
    con = duckdb.connect()
    con.execute("SET enable_progress_bar = false")
    done = (
        f"read_json({runs.sql_path(users / '*.json')}, format = 'auto')"
        if list(users.glob("*.json"))
        else "(SELECT NULL::VARCHAR AS user_id, NULL::VARCHAR AS risk, NULL::VARCHAR AS prompt_version WHERE false)"
    )
    only = ""
    if args.users:
        ids = [line.strip() for line in open(args.users, encoding="utf-8") if line.strip()]
        con.execute("CREATE TABLE only_ids (user_id VARCHAR)")
        con.executemany("INSERT INTO only_ids VALUES (?)", [(i,) for i in ids])
        only = "WHERE user_id IN (SELECT user_id FROM only_ids)"
    rows = con.execute(f"""
        WITH g AS (SELECT user_id, CASE WHEN attack_types LIKE '%stuffing%' THEN 'credential stuffing victim'
                                        ELSE persona END AS kind, label FROM read_csv({runs.sql_path(truth)})),
             c AS (SELECT user_id FROM read_parquet({runs.sql_path(folder / "job1" / "chosen_users.parquet")})),
             d AS (SELECT user_id, risk FROM {done} WHERE prompt_version = '{verdict.PROMPT_VERSION}')
        SELECT g.label, g.kind, count(*) AS users, count(c.user_id) AS chosen, count(d.user_id) AS analysed,
               count(*) FILTER (WHERE d.risk = 'high risk') AS high, count(*) FILTER (WHERE d.risk = 'not assessed') AS failed,
               count(*) FILTER (WHERE d.risk = 'low risk') AS low
        FROM (SELECT * FROM g {only}) g LEFT JOIN c USING (user_id) LEFT JOIN d USING (user_id)
        GROUP BY ALL HAVING g.kind <> 'normal' OR count(c.user_id) > 0
        ORDER BY g.label, g.kind""").fetchall()
    print(f"{'label':7} {'kind':30} {'users':>7} {'chosen':>7} {'analysed':>9} {'high':>6} {'failed':>7} {'low':>6}")
    for label, kind, *nums in rows:
        print(f"{label:7} {kind:30} " + " ".join(f"{v:>{w}}" for v, w in zip(nums, (7, 7, 9, 6, 7, 6), strict=True)))
    attack = [r for r in rows if r[0] == "attack"]
    legit = [r for r in rows if r[0] == "legit"]
    a_an, a_high = (sum(r[i] for r in attack) for i in (4, 5))
    l_an, l_high = (sum(r[i] for r in legit) for i in (4, 5))
    if a_an:
        print(f"\nAttack accounts analysed: {a_an}; high risk {a_high} ({a_high / a_an:.0%})")
    if l_an:
        print(f"Legit accounts analysed:  {l_an}; high risk {l_high} ({l_high / l_an:.0%})")
    print("(failed = not assessed by the AI; vpn_user and traveller kinds are 'legit' only by the mock's definition.)")
    print("(Per kind, the analysed users are a sample when job 2 ran with --sample or --limit.)")


if __name__ == "__main__":
    main()
