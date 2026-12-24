"""Pick a fixed test set from the mock data: the same accounts every time, a few of every kind job 1 selected.

Run:  uv run python tools/make_test_set.py [--window YYYYMMDD_HHMM] [--per-kind 20] [--out mock/test_set.txt]
Then: uv run python -m jobs.job2_analyse_users --users mock/test_set.txt
      uv run python tools/evaluate.py --users mock/test_set.txt
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import runs  # noqa: E402
from app.config import load_settings  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--window")
    parser.add_argument("--truth", default="mock/ground_truth_users.csv")
    parser.add_argument("--per-kind", type=int, default=20)
    parser.add_argument("--out", default="mock/test_set.txt")
    args = parser.parse_args()
    s = load_settings()
    folder = runs.window_dir(s.output_root, args.window)
    truth, out = PROJECT / args.truth, PROJECT / args.out
    con = duckdb.connect()
    con.execute("SET enable_progress_bar = false")
    rows = con.execute(f"""
        WITH g AS (SELECT user_id, CASE WHEN attack_types LIKE '%stuffing%' THEN 'credential stuffing victim'
                                        ELSE persona END AS kind FROM read_csv({runs.sql_path(truth)})),
             c AS (SELECT g.* FROM g SEMI JOIN
                   read_parquet({runs.sql_path(folder / "job1" / "chosen_users.parquet")}) u USING (user_id)),
             r AS (SELECT *, row_number() OVER (PARTITION BY kind ORDER BY hash(user_id || 'test-set')) AS k FROM c)
        SELECT kind, user_id FROM r WHERE k <= {int(args.per_kind)} ORDER BY kind, user_id""").fetchall()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(f"{u}\n" for _, u in rows), encoding="utf-8")
    kinds: dict[str, int] = {}
    for kind, _ in rows:
        kinds[kind] = kinds.get(kind, 0) + 1
    for kind, count in sorted(kinds.items()):
        print(f"{kind:32} {count}")
    print(f"{len(rows)} accounts written to {out}")


if __name__ == "__main__":
    main()
