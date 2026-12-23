"""Score a window's results against the mock ground truth (mock data only: real logs have no ground truth).

Run:  uv run python tools/evaluate.py [--window YYYYMMDD_HHMM] [--truth mock/ground_truth_users.csv]
Shows, per kind of user: how many were chosen by job 1, analysed by job 2, and what risk they got.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import runs  # noqa: E402
from app.config import load_settings  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--window")
    parser.add_argument("--truth", default="mock/ground_truth_users.csv")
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
        f"read_json('{users.as_posix()}/*.json', format = 'auto')"
        if list(users.glob("*.json"))
        else "(SELECT NULL::VARCHAR AS user_id, NULL::VARCHAR AS risk WHERE false)"
    )
    rows = con.execute(f"""
        WITH g AS (SELECT user_id, CASE WHEN attack_types LIKE '%stuffing%' THEN 'credential stuffing victim'
                                        ELSE persona END AS kind, label FROM read_csv('{truth.as_posix()}')),
             c AS (SELECT user_id FROM read_parquet('{(folder / "job1" / "chosen_users.parquet").as_posix()}')),
             d AS (SELECT user_id, risk FROM {done})
        SELECT g.label, g.kind, count(*) AS users, count(c.user_id) AS chosen, count(d.user_id) AS analysed,
               count(*) FILTER (WHERE d.risk = 'high risk') AS high, count(*) FILTER (WHERE d.risk = 'unsure') AS unsure,
               count(*) FILTER (WHERE d.risk = 'low risk') AS low
        FROM g LEFT JOIN c USING (user_id) LEFT JOIN d USING (user_id)
        GROUP BY ALL HAVING g.kind <> 'normal' OR count(c.user_id) > 0
        ORDER BY g.label, g.kind""").fetchall()
    print(f"{'label':7} {'kind':30} {'users':>7} {'chosen':>7} {'analysed':>9} {'high':>6} {'unsure':>7} {'low':>6}")
    for label, kind, *nums in rows:
        print(f"{label:7} {kind:30} " + " ".join(f"{v:>{w}}" for v, w in zip(nums, (7, 7, 9, 6, 7, 6), strict=True)))
    attack = [r for r in rows if r[0] == "attack"]
    legit = [r for r in rows if r[0] == "legit"]
    a_an, a_high, a_unsure = (sum(r[i] for r in attack) for i in (4, 5, 6))
    l_an, l_high, l_unsure = (sum(r[i] for r in legit) for i in (4, 5, 6))
    if a_an:
        print(
            f"\nAttack users analysed: {a_an}; high risk {a_high} ({a_high / a_an:.0%}), "
            f"high or unsure {(a_high + a_unsure) / a_an:.0%}"
        )
    if l_an:
        print(f"Legit users analysed:  {l_an}; wrongly high risk {l_high} ({l_high / l_an:.0%}), unsure {l_unsure}")
    print("(Per kind, the analysed users are a sample when job 2 ran with --sample or --limit.)")


if __name__ == "__main__":
    main()
