"""The IP database: download it, prepare it once, and look IPs up in it (all in DuckDB, no internet needed to look up).

Sources (all free; credit DB-IP in every report, CC BY 4.0):
  - DB-IP Lite city:  IP range -> country, region, city, latitude, longitude
  - DB-IP Lite ASN:   IP range -> network owner (ASN number and organisation name)
  - AWS and Google Cloud published IP ranges -> tag `cloud`
  - Tor Project exit list -> tag `tor`

An IP is turned into a number (its *key*) so that "is this IP inside this range" is a fast sorted join (ASOF join).
IPv4: the whole 32-bit address. IPv6: the first 64 bits (the network part), enough for country and owner ranges.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb

log = logging.getLogger(__name__)

MANIFEST = "manifest.json"
CITY_PARQUET = "ip_city.parquet"
ASN_PARQUET = "ip_asn.parquet"
CLOUD_PARQUET = "ip_cloud.parquet"
TOR_FILE = "tor-exits.txt"
AWS_FILE = "aws-ip-ranges.json"
GOOGLE_FILE = "google-cloud.json"

# SQL helpers that turn an IP string into (version, key). Defined once per connection.
SQL_MACROS = r"""
CREATE OR REPLACE MACRO ipw_clean(s) AS regexp_replace(lower(trim(s)), '^::ffff:(\d+\.\d+\.\d+\.\d+)$', '\1');
CREATE OR REPLACE MACRO ipw_version(s) AS CASE
    WHEN regexp_full_match(s, '\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}') THEN 4
    WHEN regexp_full_match(s, '[0-9a-f:]+') AND contains(s, ':') THEN 6 END;
CREATE OR REPLACE MACRO ipw_octet(x) AS CASE WHEN TRY_CAST(x AS UBIGINT) <= 255 THEN TRY_CAST(x AS UBIGINT) END;
CREATE OR REPLACE MACRO ipw_v4_key(s) AS
    (ipw_octet(split_part(s, '.', 1)) << 24) + (ipw_octet(split_part(s, '.', 2)) << 16)
  + (ipw_octet(split_part(s, '.', 3)) << 8) + ipw_octet(split_part(s, '.', 4));
CREATE OR REPLACE MACRO ipw_v6_left(s) AS CASE
    WHEN NOT contains(s, '::') THEN string_split(s, ':')
    WHEN split_part(s, '::', 1) = '' THEN []::VARCHAR[]
    ELSE string_split(split_part(s, '::', 1), ':') END;
CREATE OR REPLACE MACRO ipw_v6_right(s) AS CASE
    WHEN contains(s, '::') AND split_part(s, '::', 2) <> '' THEN string_split(split_part(s, '::', 2), ':')
    ELSE []::VARCHAR[] END;
CREATE OR REPLACE MACRO ipw_zeros(n) AS CASE WHEN n > 0 THEN string_split(rtrim(repeat('0:', n), ':'), ':')
    ELSE []::VARCHAR[] END;
CREATE OR REPLACE MACRO ipw_v6_groups(s) AS list_concat(
    ipw_v6_left(s),
    ipw_zeros(8 - len(ipw_v6_left(s)) - len(ipw_v6_right(s))),
    ipw_v6_right(s));
CREATE OR REPLACE MACRO ipw_hex(g) AS TRY_CAST(('0x' || g) AS UBIGINT);
CREATE OR REPLACE MACRO ipw_v6_key_g(g) AS
    (ipw_hex(g[1]) << 48) + (ipw_hex(g[2]) << 32) + (ipw_hex(g[3]) << 16) + ipw_hex(g[4]);
CREATE OR REPLACE MACRO ipw_key(s) AS CASE ipw_version(s)
    WHEN 4 THEN ipw_v4_key(s)
    WHEN 6 THEN ipw_v6_key_g(ipw_v6_groups(s)) END;
"""


def _q(path: Path) -> str:
    """A file path as a quoted SQL string: safe for folder names with an apostrophe."""
    return "'" + path.as_posix().replace("'", "''") + "'"


def add_macros(con: duckdb.DuckDBPyConnection) -> None:
    con.execute(SQL_MACROS)


def python_key(ip: str) -> tuple[int, int] | None:
    """The same (version, key) in Python; used for the small cloud lists and in tests."""
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return None
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return (4, int(addr)) if addr.version == 4 else (6, int(addr) >> 64)


# --- Download -----------------------------------------------------------------------------------


def manifest(ref_dir: Path) -> dict:
    path = ref_dir / MANIFEST
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def is_ready(ref_dir: Path) -> bool:
    return all((ref_dir / name).exists() for name in (CITY_PARQUET, ASN_PARQUET, CLOUD_PARQUET))


def age_days(ref_dir: Path) -> float | None:
    when = manifest(ref_dir).get("downloaded_at")
    if not when:
        return None
    return (datetime.now(UTC) - datetime.fromisoformat(when)).total_seconds() / 86400


def _fetch(url: str, target: Path, timeout: int) -> None:
    """Download to a temporary name first, so a failed download never replaces a good file."""
    part = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "ip-watch/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response, open(part, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
    part.replace(target)


def _months_to_try(now: datetime) -> list[str]:
    """DB-IP publishes one file a month; early in a month this month's file may not exist yet."""
    first = now.replace(day=1)
    return [first.strftime("%Y-%m"), (first - timedelta(days=1)).strftime("%Y-%m")]


def download(ref_dir: Path, url_template: str, cloud_urls: tuple[str, ...], tor_url: str, timeout: int) -> str:
    """Download every source, then prepare. Returns the DB-IP month used. Raises if DB-IP fails."""
    ref_dir.mkdir(parents=True, exist_ok=True)
    month_used = ""
    for month in _months_to_try(datetime.now(UTC)):
        try:
            for kind in ("city", "asn"):
                name = f"dbip-{kind}-lite-{month}.csv.gz"
                _fetch(url_template.format(kind=kind, month=month), ref_dir / name, timeout)
            month_used = month
            break
        except OSError as error:  # urllib errors are OSErrors
            log.warning("DB-IP %s not downloaded: %s", month, error)
    if not month_used:
        raise RuntimeError("the DB-IP files could not be downloaded")
    for url in cloud_urls:
        target = ref_dir / (AWS_FILE if "amazonaws" in url else GOOGLE_FILE if "gstatic" in url else Path(url).name)
        try:
            _fetch(url, target, timeout)
        except OSError as error:
            log.warning("Cloud range list not downloaded (%s): %s", url, error)
    try:
        _fetch(tor_url, ref_dir / TOR_FILE, timeout)
    except OSError as error:
        log.warning("Tor exit list not downloaded: %s", error)
    prepare(ref_dir, month_used)
    return month_used


# --- Prepare (once per download) ----------------------------------------------------------------


def _latest(ref_dir: Path, kind: str) -> Path:
    files = sorted(ref_dir.glob(f"dbip-{kind}-lite-*.csv.gz"))
    if not files:
        raise FileNotFoundError(f"no dbip-{kind}-lite-*.csv.gz in {ref_dir}")
    return files[-1]


def _cloud_rows(ref_dir: Path) -> list[tuple[int, int, int, str]]:
    """(version, start_key, end_key, label) for each published cloud range."""
    rows: list[tuple[int, int, int, str]] = []

    def add(cidr: str, label: str) -> None:
        net = ipaddress.ip_network(cidr, strict=False)
        start, end = python_key(str(net.network_address)), python_key(str(net.broadcast_address))
        if start and end:
            rows.append((start[0], start[1], end[1], label))

    aws = ref_dir / AWS_FILE
    if aws.exists():
        data = json.loads(aws.read_text(encoding="utf-8"))
        for p in data.get("prefixes", []):
            if p.get("service") == "EC2":
                add(p["ip_prefix"], f"AWS EC2 {p.get('region', '')}".strip())
        for p in data.get("ipv6_prefixes", []):
            if p.get("service") == "EC2":
                add(p["ipv6_prefix"], f"AWS EC2 {p.get('region', '')}".strip())
    google = ref_dir / GOOGLE_FILE
    if google.exists():
        data = json.loads(google.read_text(encoding="utf-8"))
        for p in data.get("prefixes", []):
            cidr = p.get("ipv4Prefix") or p.get("ipv6Prefix")
            if cidr:
                add(cidr, f"Google Cloud {p.get('scope', '')}".strip())
    return _merge(rows)


def _merge(rows: list[tuple[int, int, int, str]]) -> list[tuple[int, int, int, str]]:
    """Join overlapping or nested ranges, so the sorted (ASOF) lookup finds the range that holds an IP."""
    merged: list[list] = []
    for version, start, end, label in sorted(rows):
        last = merged[-1] if merged else None
        if last and last[0] == version and start <= last[2] + 1:
            last[2] = max(last[2], end)
        else:
            merged.append([version, start, end, label])
    return [tuple(r) for r in merged]


def prepare(ref_dir: Path, month: str | None = None) -> None:
    """Turn the downloaded files into small sorted Parquet tables that job 1 joins against."""
    city, asn = _latest(ref_dir, "city"), _latest(ref_dir, "asn")
    con = duckdb.connect()
    con.execute("SET enable_progress_bar = false")
    add_macros(con)
    con.execute(f"""
        COPY (
          SELECT ipw_version(s) AS version, ipw_key(s) AS start_key, ipw_key(e) AS end_key,
                 country, NULLIF(region, '') AS region, NULLIF(city, '') AS city, lat, lon
          FROM (SELECT ipw_clean(column0) s, ipw_clean(column1) e, column3 country, column4 region,
                       column5 city, column6::DOUBLE lat, column7::DOUBLE lon
                FROM read_csv({_q(city)}, header = false, all_varchar = true))
          WHERE ipw_version(s) IS NOT NULL AND country IS NOT NULL AND country <> 'ZZ'
          ORDER BY version, start_key
        ) TO {_q(ref_dir / CITY_PARQUET)} (FORMAT parquet, COMPRESSION zstd)""")
    con.execute(f"""
        COPY (
          SELECT ipw_version(s) AS version, ipw_key(s) AS start_key, ipw_key(e) AS end_key,
                 TRY_CAST(column2 AS INTEGER) AS asn, column3 AS owner
          FROM (SELECT ipw_clean(column0) s, ipw_clean(column1) e, column2, column3
                FROM read_csv({_q(asn)}, header = false, all_varchar = true))
          WHERE ipw_version(s) IS NOT NULL
          ORDER BY version, start_key
        ) TO {_q(ref_dir / ASN_PARQUET)} (FORMAT parquet, COMPRESSION zstd)""")
    con.execute("CREATE TABLE cloud (version INTEGER, start_key UBIGINT, end_key UBIGINT, label VARCHAR)")
    rows = _cloud_rows(ref_dir)
    if rows:
        con.executemany("INSERT INTO cloud VALUES (?, ?, ?, ?)", rows)
    con.execute(
        f"COPY (SELECT * FROM cloud ORDER BY version, start_key) TO {_q(ref_dir / CLOUD_PARQUET)} (FORMAT parquet)"
    )
    con.close()
    tor = ref_dir / TOR_FILE
    info = {
        "downloaded_at": manifest(ref_dir).get("downloaded_at") if month is None else datetime.now(UTC).isoformat(),
        "dbip_city_file": city.name,
        "dbip_asn_file": asn.name,
        "dbip_month": month or city.name.removeprefix("dbip-city-lite-").removesuffix(".csv.gz"),
        "cloud_ranges": len(rows),
        "tor_exits": sum(1 for line in tor.read_text(encoding="utf-8").splitlines() if line.strip())
        if tor.exists()
        else 0,
        "prepared_at": datetime.now(UTC).isoformat(),
    }
    if not info["downloaded_at"]:
        info["downloaded_at"] = datetime.fromtimestamp(city.stat().st_mtime, UTC).isoformat()
    (ref_dir / MANIFEST).write_text(json.dumps(info, indent=2), encoding="utf-8")


def refresh_if_old(
    ref_dir: Path, max_age_days: int, url_template: str, cloud_urls: tuple[str, ...], tor_url: str, timeout: int
) -> dict:
    """Download when the files are missing or older than `max_age_days`. A failed download keeps the old files."""
    age = age_days(ref_dir)
    if (
        not is_ready(ref_dir)
        and list(ref_dir.glob("dbip-city-lite-*.csv.gz"))
        and list(ref_dir.glob("dbip-asn-lite-*.csv.gz"))
    ):
        log.info("IP database files found but not prepared: preparing")
        prepare(ref_dir)
        age = age_days(ref_dir)
    if is_ready(ref_dir) and age is not None and age < max_age_days:
        log.info("IP database is %.1f days old: no download needed", age)
        return manifest(ref_dir)
    try:
        month = download(ref_dir, url_template, cloud_urls, tor_url, timeout)
        log.info("IP database downloaded and prepared (DB-IP %s)", month)
    except (RuntimeError, OSError) as error:
        if not is_ready(ref_dir):
            raise RuntimeError(f"no IP database and the download failed: {error}") from error
        log.warning("IP database download failed, using the old files (%.1f days old): %s", age or -1, error)
    return manifest(ref_dir)


# --- Look up ------------------------------------------------------------------------------------


def lookup_sql(ref_dir: Path, ips_table: str) -> str:
    """SQL that adds country, city, lat, lon, asn, owner, cloud label and Tor flag to `ips_table(ip)`."""
    tor = ref_dir / TOR_FILE
    tor_sql = (
        (
            f"(SELECT DISTINCT trim(column0) AS ip FROM read_csv({_q(tor)}, header = false, "
            "columns = {'column0': 'VARCHAR'}))"
        )
        if tor.exists()
        else "(SELECT NULL::VARCHAR AS ip WHERE false)"
    )
    return f"""
    WITH k AS (SELECT ip, ipw_version(ipw_clean(ip)) AS version, ipw_key(ipw_clean(ip)) AS key FROM {ips_table}),
    kv AS (SELECT * FROM k WHERE key IS NOT NULL),
    c AS (SELECT kv.ip, CASE WHEN kv.key <= r.end_key THEN r.country END AS country,
                 CASE WHEN kv.key <= r.end_key THEN r.region END AS region,
                 CASE WHEN kv.key <= r.end_key THEN r.city END AS city,
                 CASE WHEN kv.key <= r.end_key THEN r.lat END AS lat,
                 CASE WHEN kv.key <= r.end_key THEN r.lon END AS lon
          FROM kv ASOF LEFT JOIN read_parquet({_q(ref_dir / CITY_PARQUET)}) r
            ON kv.version = r.version AND kv.key >= r.start_key),
    a AS (SELECT kv.ip, CASE WHEN kv.key <= r.end_key THEN r.asn END AS asn,
                 CASE WHEN kv.key <= r.end_key THEN r.owner END AS owner
          FROM kv ASOF LEFT JOIN read_parquet({_q(ref_dir / ASN_PARQUET)}) r
            ON kv.version = r.version AND kv.key >= r.start_key),
    g AS (SELECT kv.ip, CASE WHEN kv.key <= r.end_key THEN r.label END AS cloud
          FROM kv ASOF LEFT JOIN read_parquet({_q(ref_dir / CLOUD_PARQUET)}) r
            ON kv.version = r.version AND kv.key >= r.start_key),
    t AS {tor_sql}
    SELECT k.ip, k.version, c.country, c.region, c.city, c.lat, c.lon, a.asn, a.owner, g.cloud,
           (t.ip IS NOT NULL) AS tor
    FROM k LEFT JOIN c USING (ip) LEFT JOIN a USING (ip) LEFT JOIN g USING (ip)
    LEFT JOIN t ON t.ip = ipw_clean(k.ip)
    """
