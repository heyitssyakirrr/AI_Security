"""Job 1's counting: read the log once, look up each distinct IP, count the facts, choose the accounts the LLM checks.

Everything is SQL in DuckDB, so 18M rows take seconds and the rules are easy to read in one place.
Only facts are counted: the log itself, the IP database (country, network owner) and published lists (Tor, cloud).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from app import ip_lookup
from app.config import Settings

# The rules that choose an account, in the order they are shown.
REASONS = ["cloud_or_tor", "shared_brief_ip", "foreign_ip"]
REASON_TEXT = {
    "cloud_or_tor": "an IP on the Tor exit list or in a published cloud range",
    "shared_brief_ip": "an IP used briefly by many accounts",
    "foreign_ip": "an IP outside the home country",
}


@dataclass(frozen=True)
class Source:
    """Where the log is and what its columns are called."""

    path: Path
    time_col: str = "event_time"
    user_col: str = "user_id"
    ip_col: str = "ip_address"

    def sql(self) -> str:
        p = self.path.as_posix().replace("'", "''")
        reader = (
            f"read_parquet('{p}')"
            if self.path.suffix.lower() == ".parquet"
            else f"read_csv('{p}', header = true, all_varchar = true)"
        )
        return (
            f'SELECT TRY_CAST("{self.time_col}" AS TIMESTAMP) AS t, CAST("{self.user_col}" AS VARCHAR) AS u, '
            f'ipw_clean(CAST("{self.ip_col}" AS VARCHAR)) AS ip FROM {reader}'
        )


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET enable_progress_bar = false")
    ip_lookup.add_macros(con)
    return con


def load_and_lookup(con: duckdb.DuckDBPyConnection, source: Source, ref_dir: Path) -> dict:
    """Tables `user_ip` (one row per account and IP) and `ip_info` (one row per distinct IP). Returns counts."""
    con.execute(f"CREATE OR REPLACE VIEW raw AS {source.sql()}")
    con.execute(
        "CREATE OR REPLACE VIEW src AS SELECT * FROM raw "
        "WHERE t IS NOT NULL AND u IS NOT NULL AND u <> '' AND ip IS NOT NULL AND ip <> ''"
    )
    con.execute("""
        CREATE OR REPLACE TABLE user_ip AS
        SELECT u, ip, count(*)::INTEGER AS n, min(t) AS first_t, max(t) AS last_t FROM src GROUP BY u, ip""")
    con.execute("CREATE OR REPLACE TABLE ips AS SELECT DISTINCT ip FROM user_ip")
    con.execute(f"CREATE OR REPLACE TABLE ip_info AS {ip_lookup.lookup_sql(ref_dir, 'ips')}")
    rows, users, first_t, last_t = con.execute(
        "SELECT sum(n), count(DISTINCT u), min(first_t), max(last_t) FROM user_ip"
    ).fetchone()
    distinct_ips, missed = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE country IS NULL) FROM ip_info"
    ).fetchone()
    all_rows = con.execute("SELECT count(*) FROM raw").fetchone()[0]
    skipped = int(all_rows) - int(rows or 0)
    return {
        "rows": int(rows or 0),
        "rows_skipped": skipped,
        "rows_skipped_share": round(skipped / all_rows, 4) if all_rows else 0.0,
        "users": int(users or 0),
        "first_event": first_t,
        "last_event": last_t,
        "distinct_ips": int(distinct_ips),
        "ips_not_found": int(missed),
        "ip_not_found_share": round(missed / distinct_ips, 4) if distinct_ips else 0.0,
    }


def choose(con: duckdb.DuckDBPyConnection, s: Settings) -> dict:
    """Tables `ip_stats` (accounts per IP) and `chosen(u, reasons, priority)`. Returns the accounts per rule.

    An account is "brief" on an IP when it had at most IPW_BRIEF_TOUCH_ROWS events there (whatever it did
    elsewhere). An IP is "used briefly by many accounts" when at least IPW_SHARED_IP_MIN_USERS accounts were brief
    on it and they are at least IPW_SHARED_IP_MIN_BRIEF_SHARE of its accounts. An account is chosen for it only if
    it was one of the brief accounts: an ordinary customer who used the same IP normally is not.
    """
    brief = f"ui.n <= {s.brief_touch_rows}"
    con.execute(f"""
        CREATE OR REPLACE TABLE ip_stats AS
        SELECT *, (brief_users >= {s.shared_ip_min_users}
                   AND brief_users >= {s.shared_ip_min_brief_share} * users) AS shared_brief
        FROM (SELECT ip, count(*)::INTEGER AS users,
                     count(*) FILTER (WHERE {brief})::INTEGER AS brief_users,
                     min(first_t) FILTER (WHERE {brief}) AS brief_first,
                     max(last_t) FILTER (WHERE {brief}) AS brief_last
              FROM user_ip ui GROUP BY ip)""")
    home = s.home_country.replace("'", "''")
    con.execute(f"""
        CREATE OR REPLACE TABLE user_flags AS
        SELECT ui.u,
               bool_or(i.country IS NOT NULL AND i.country <> '{home}') AS foreign_ip,
               bool_or(i.cloud IS NOT NULL OR i.tor) AS cloud_or_tor,
               bool_or({brief} AND st.shared_brief) AS shared_brief_ip  -- this account was one of the brief ones
        FROM user_ip ui JOIN ip_info i USING (ip) JOIN ip_stats st USING (ip) GROUP BY ui.u""")
    con.execute("""
        CREATE OR REPLACE TABLE chosen AS
        SELECT u,
               string_split(concat_ws(',', CASE WHEN cloud_or_tor THEN 'cloud_or_tor' END,
                                 CASE WHEN shared_brief_ip THEN 'shared_brief_ip' END,
                                 CASE WHEN foreign_ip THEN 'foreign_ip' END), ',') AS reasons,
               (cloud_or_tor::INT + shared_brief_ip::INT) AS priority
        FROM user_flags
        WHERE foreign_ip OR cloud_or_tor OR shared_brief_ip""")
    counts = dict(
        con.execute("SELECT r, count(*) FROM (SELECT unnest(reasons) AS r FROM chosen) GROUP BY r").fetchall()
    )
    return {reason: int(counts.get(reason, 0)) for reason in REASONS}


def card_tables(con: duckdb.DuckDBPyConnection, s: Settings) -> None:
    """Tables for the chosen accounts only: `chosen_ips` (their IPs with facts) and `stretches` (country timeline)."""
    con.execute(f"""
        CREATE OR REPLACE TABLE chosen_ips AS
        SELECT ui.u, ui.ip, ui.n AS events, ui.first_t, ui.last_t, i.country, i.asn, i.owner, i.cloud, i.tor,
               st.users - 1 AS other_users,
               st.brief_users - (ui.n <= {s.brief_touch_rows})::INT AS other_brief_users,
               st.brief_first, st.brief_last,
               (ui.n <= {s.brief_touch_rows} AND st.shared_brief) AS shared_brief  -- this account was brief there
        FROM user_ip ui SEMI JOIN chosen c ON c.u = ui.u
        JOIN ip_info i USING (ip) JOIN ip_stats st USING (ip)""")
    con.execute("""
        CREATE OR REPLACE TABLE stretches AS
        WITH e AS (
          SELECT s.u, s.t, s.ip, coalesce(i.country, '??') AS country
          FROM src s SEMI JOIN chosen c ON c.u = s.u JOIN ip_info i ON i.ip = s.ip),
        g AS (SELECT *, CASE WHEN country = lag(country) OVER w THEN 0 ELSE 1 END AS new_run
              FROM e WINDOW w AS (PARTITION BY u ORDER BY t, ip)),
        r AS (SELECT *, sum(new_run) OVER (PARTITION BY u ORDER BY t, ip ROWS UNBOUNDED PRECEDING) AS run FROM g),
        s AS (SELECT u, run::INTEGER AS run, any_value(country) AS country, min(t) AS start_t, max(t) AS end_t,
                     count(*)::INTEGER AS events, count(DISTINCT ip)::INTEGER AS ips
              FROM r GROUP BY u, run),
        n AS (SELECT *, lead(start_t) OVER w AS next_start, lead(country) OVER w AS next_country
              FROM s WINDOW w AS (PARTITION BY u ORDER BY run))
        SELECT u, run, country, start_t, end_t, events, ips, next_country,
               CASE WHEN next_start IS NOT NULL THEN date_diff('second', end_t, next_start) / 60.0 END AS gap_min
        FROM n""")


def export(con: duckdb.DuckDBPyConnection, folder: Path) -> None:
    """Write job 1's tables as Parquet for jobs 2 and 3 (and for anyone who wants to look)."""
    folder.mkdir(parents=True, exist_ok=True)
    out = {
        "chosen_users.parquet": """SELECT c.u AS user_id, c.reasons, c.priority, t.events, t.ips
                                   FROM chosen c
                                   JOIN (SELECT u, sum(n)::INTEGER AS events, count(*)::INTEGER AS ips
                                         FROM user_ip GROUP BY u) t USING (u)""",
        "chosen_ips.parquet": "SELECT u AS user_id, * EXCLUDE (u) FROM chosen_ips",
        "stretches.parquet": "SELECT u AS user_id, * EXCLUDE (u) FROM stretches",
        "ip_lookup.parquet": """SELECT i.ip, i.version, i.country, i.asn, i.owner, i.cloud, i.tor,
                                       s.users, s.brief_users, s.brief_first, s.brief_last, s.shared_brief
                                FROM ip_info i JOIN ip_stats s USING (ip)""",
    }
    for name, sql in out.items():
        target = (folder / name).as_posix().replace("'", "''")
        con.execute(f"COPY ({sql}) TO '{target}' (FORMAT parquet, COMPRESSION zstd)")
