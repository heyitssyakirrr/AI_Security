"""Job 1's counting: read the log once, look up each distinct IP, count the facts, choose the users the LLM checks.

Everything is SQL in DuckDB, so 18M rows take seconds and the rules are easy to read in one place.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from app import ip_lookup
from app.config import Settings

# The reasons a user is chosen, in the order they are shown.
REASONS = ["cloud_or_tor", "foreign_ip", "shared_minor_ip", "many_ips_fast", "random_check"]
REASON_TEXT = {
    "cloud_or_tor": "an IP in a published cloud range or on the Tor exit list",
    "foreign_ip": "an IP outside Malaysia",
    "shared_minor_ip": "an IP that many other customers used only briefly",
    "many_ips_fast": "many new IPs within one hour",
    "random_check": "random check (a sample of users the rules did not choose)",
}


@dataclass(frozen=True)
class Source:
    """Where the log is and what its columns are called."""

    path: Path
    time_col: str = "event_time"
    user_col: str = "user_id"
    ip_col: str = "ip_address"

    def sql(self) -> str:
        p = self.path.as_posix()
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
    """Tables `user_ip` (one row per user and IP) and `ip_info` (one row per distinct IP). Returns counts."""
    con.execute(
        f"CREATE OR REPLACE VIEW src AS SELECT * FROM ({source.sql()}) "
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
    skipped = con.execute(
        "SELECT count(*) FROM (" + source.sql() + ") WHERE t IS NULL OR u IS NULL OR ip IS NULL"
    ).fetchone()[0]
    return {
        "rows": int(rows or 0),
        "rows_skipped": int(skipped),
        "users": int(users or 0),
        "first_event": first_t,
        "last_event": last_t,
        "distinct_ips": int(distinct_ips),
        "ips_not_found": int(missed),
        "ip_not_found_share": round(missed / distinct_ips, 4) if distinct_ips else 0.0,
    }


def choose(con: duckdb.DuckDBPyConnection, s: Settings, window: str) -> dict:
    """Table `chosen(u, reasons, priority)`. Returns the number of users per reason."""
    con.execute("""
        CREATE OR REPLACE TABLE user_tot AS
        SELECT u, sum(n)::INTEGER AS events, count(*)::INTEGER AS ip_count FROM user_ip GROUP BY u""")
    con.execute(f"""
        CREATE OR REPLACE TABLE ip_stats AS
        SELECT ip, count(*)::INTEGER AS users,
               count(*) FILTER (WHERE ui.n <= {s.brief_touch_rows} AND ut.events > ui.n)::INTEGER AS brief_users
        FROM user_ip ui JOIN user_tot ut USING (u) GROUP BY ip""")
    con.execute(f"""
        CREATE OR REPLACE TABLE user_flags AS
        WITH per_user AS (
          SELECT ui.u,
                 bool_or(i.country IS NOT NULL AND i.country <> '{s.home_country}') AS foreign_ip,
                 bool_or(i.cloud IS NOT NULL OR i.tor) AS cloud_or_tor,
                 bool_or(ui.n <= {s.brief_touch_rows} AND st.brief_users >= {s.shared_ip_min_users}
                         AND st.brief_users >= {s.shared_ip_min_brief_share} * st.users) AS shared_minor_ip
          FROM user_ip ui JOIN ip_info i USING (ip) JOIN ip_stats st USING (ip) GROUP BY ui.u),
        per_hour AS (
          SELECT u, max(c) AS max_new_ips_in_hour
          FROM (SELECT u, date_trunc('hour', first_t) AS h, count(*) AS c FROM user_ip GROUP BY u, h) GROUP BY u)
        SELECT p.*, h.max_new_ips_in_hour >= {s.many_ips_per_hour} AS many_ips_fast, h.max_new_ips_in_hour
        FROM per_user p JOIN per_hour h USING (u)""")
    any_rule = "foreign_ip OR cloud_or_tor OR shared_minor_ip OR many_ips_fast"
    share = int(round(s.random_check_share * 1_000_000))
    con.execute(f"""
        CREATE OR REPLACE TABLE chosen AS
        SELECT u,
               string_split(concat_ws(',', CASE WHEN cloud_or_tor THEN 'cloud_or_tor' END,
                                 CASE WHEN foreign_ip THEN 'foreign_ip' END,
                                 CASE WHEN shared_minor_ip THEN 'shared_minor_ip' END,
                                 CASE WHEN many_ips_fast THEN 'many_ips_fast' END,
                                 CASE WHEN NOT ({any_rule}) THEN 'random_check' END), ',') AS reasons,
               (cloud_or_tor::INT + foreign_ip::INT + shared_minor_ip::INT + many_ips_fast::INT) AS priority
        FROM user_flags
        WHERE ({any_rule}) OR hash(u || '{window}') % 1000000 < {share}""")
    counts = dict(
        con.execute("SELECT r, count(*) FROM (SELECT unnest(reasons) AS r FROM chosen) GROUP BY r").fetchall()
    )
    return {reason: int(counts.get(reason, 0)) for reason in REASONS}


def card_tables(con: duckdb.DuckDBPyConnection, s: Settings) -> None:
    """Tables for the chosen users only: `chosen_ips` (their IPs with facts) and `stretches` (country timeline)."""
    con.execute(f"""
        CREATE OR REPLACE TABLE chosen_ips AS
        SELECT ui.u, ui.ip, ui.n AS events, ui.first_t, ui.last_t, i.country, i.region, i.city, i.lat, i.lon,
               i.asn, i.owner, i.cloud, i.tor, st.users - 1 AS other_users,
               st.brief_users - (ui.n <= {s.brief_touch_rows} AND ut.events > ui.n)::INT AS other_brief_users,
               (ui.n <= {s.brief_touch_rows} AND ut.events > ui.n AND st.brief_users >= {s.shared_ip_min_users}
                AND st.brief_users >= {s.shared_ip_min_brief_share} * st.users) AS shared_brief
        FROM user_ip ui SEMI JOIN chosen c ON c.u = ui.u
        JOIN ip_info i USING (ip) JOIN ip_stats st USING (ip) JOIN user_tot ut ON ut.u = ui.u""")
    con.execute("""
        CREATE OR REPLACE TABLE stretches AS
        WITH e AS (
          SELECT s.u, s.t, s.ip, coalesce(i.country, '??') AS country
          FROM src s SEMI JOIN chosen c ON c.u = s.u JOIN ip_info i ON i.ip = s.ip),
        g AS (SELECT *, CASE WHEN country = lag(country) OVER w THEN 0 ELSE 1 END AS new_run
              FROM e WINDOW w AS (PARTITION BY u ORDER BY t, ip)),
        r AS (SELECT *, sum(new_run) OVER (PARTITION BY u ORDER BY t, ip ROWS UNBOUNDED PRECEDING) AS run FROM g),
        s AS (SELECT u, run::INTEGER AS run, any_value(country) AS country, min(t) AS start_t, max(t) AS end_t,
                     count(*)::INTEGER AS events, count(DISTINCT ip)::INTEGER AS ips,
                     arg_min(ip, t) AS first_ip, arg_max(ip, t) AS last_ip
              FROM r GROUP BY u, run),
        n AS (SELECT *, lead(start_t) OVER w AS next_start, lead(country) OVER w AS next_country,
                     lead(first_ip) OVER w AS next_first_ip
              FROM s WINDOW w AS (PARTITION BY u ORDER BY run))
        SELECT n.u, n.run, n.country, n.start_t, n.end_t, n.events, n.ips, n.next_country, n.last_ip,
               n.next_first_ip,
               CASE WHEN n.next_start IS NOT NULL THEN date_diff('second', n.end_t, n.next_start) / 60.0 END
                 AS gap_min,
               CASE WHEN a.lat IS NOT NULL AND b.lat IS NOT NULL THEN round(2 * 6371 * asin(sqrt(
                    power(sin(radians(b.lat - a.lat) / 2), 2)
                    + cos(radians(a.lat)) * cos(radians(b.lat)) * power(sin(radians(b.lon - a.lon) / 2), 2))))
               END AS km
        FROM n LEFT JOIN ip_info a ON a.ip = n.last_ip LEFT JOIN ip_info b ON b.ip = n.next_first_ip""")


def export(con: duckdb.DuckDBPyConnection, folder: Path) -> None:
    """Write job 1's tables as Parquet for jobs 2 and 3 (and for anyone who wants to look)."""
    folder.mkdir(parents=True, exist_ok=True)
    out = {
        "chosen_users.parquet": """SELECT c.u AS user_id, c.reasons, c.priority, t.events, t.ip_count AS ips,
                                          f.max_new_ips_in_hour
                                   FROM chosen c JOIN user_tot t USING (u) JOIN user_flags f USING (u)""",
        "chosen_ips.parquet": "SELECT u AS user_id, * EXCLUDE (u) FROM chosen_ips",
        "stretches.parquet": "SELECT u AS user_id, * EXCLUDE (u) FROM stretches",
        "ip_lookup.parquet": "SELECT i.*, s.users, s.brief_users FROM ip_info i JOIN ip_stats s USING (ip)",
    }
    for name, sql in out.items():
        con.execute(f"COPY ({sql}) TO '{(folder / name).as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
