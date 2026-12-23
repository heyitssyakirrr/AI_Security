"""Make mock WebSEAL activity rows (event_time, user_id, ip_address) that use REAL IP ranges.

The people and their behaviour are invented; the IP addresses are drawn from real ranges in the DB-IP database
(e.g. TM, Maxis, Singtel, Amazon, M247, real Tor exits), so job 1's lookup is tested for real.
Needs the IP database in reference/ (this script downloads it if missing).

Shape: 18,300,000 rows, 104,768 users, 22 Dec 2026 20:00 to 23 Dec 2026 10:00 (Malaysia time).

Who is in it (ground truth goes to mock/ground_truth_users.csv, never into the activity file):
  legit   normal Malaysian users (home broadband + mobile; mobile IPs shared by many users, like CGNAT),
          travellers who fly during the window, users already abroad (some still on a Malaysian roaming IP),
          Johor-Singapore commuters, VPN users whose exit country changes
  attack  parallel login from abroad, impossible travel, Tor, proxy rotation across countries, credential
          stuffing from abroad, credential stuffing through one Malaysian home IP, slow stuffing (one row per
          victim over the night), Malaysian residential-proxy takeover (the blind spot: looks like a home IP)

Run:  uv run --group mock python tools/make_mock_data.py [--full-csv]     (about 2-4 minutes)
"""

from __future__ import annotations

import argparse
import ipaddress
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import ip_lookup  # noqa: E402
from app.config import load_settings  # noqa: E402

SEED = 2026
N_ROWS = 18_300_000
N_USERS = 104_768
START = datetime(2026, 12, 22, 20, 0, 0)
WINDOW_S = 14 * 3600  # until 23 Dec 10:00
HOUR_WEIGHTS = np.array([1.0, 1.0, 0.9, 0.7, 0.45, 0.25, 0.15, 0.1, 0.1, 0.15, 0.35, 0.7, 0.9, 1.0])

rng = np.random.default_rng(SEED)


# ---------------------------------------------------------------------------------------------
# Real IP ranges for each kind of network
# ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Spec:
    name: str
    country: str
    owner: str  # ILIKE pattern on the DB-IP owner name
    city: str = "%"
    cloud: bool = False  # only ranges inside a published cloud range (AWS EC2 / Google Cloud)


SPECS = [
    Spec("MY-MOBILE-DIGI", "MY", "%digi telecom%"),
    Spec("MY-MOBILE-MAXIS", "MY", "%maxis%"),
    Spec("MY-MOBILE-UMOBILE", "MY", "u mobile sdn%"),
    Spec("MY-MOBILE-YES", "MY", "%ytl comm%"),
    Spec("MY-HOME-TM", "MY", "tm technology%"),
    Spec("MY-HOME-TM-JB", "MY", "tm technology%", "%johor%"),
    Spec("MY-HOME-TIME", "MY", "tt dotcom%"),
    Spec("SG-MOBILE", "SG", "singapore telecom%"),
    Spec("SG-HOME", "SG", "starhub%"),
    Spec("TH-MOBILE", "TH", "advanced wireless%"),
    Spec("TH-HOME", "TH", "true internet%"),
    Spec("ID-MOBILE", "ID", "pt. telekomunikasi selular%"),
    Spec("JP-MOBILE", "JP", "kddi%"),
    Spec("JP-HOME", "JP", "ntt communications%"),
    Spec("SA-MOBILE", "SA", "saudi telecom%"),
    Spec("AU-MOBILE", "AU", "telstra%"),
    Spec("GB-HOME", "GB", "british telecom%"),
    Spec("VN-HOME", "VN", "viettel%"),
    Spec("NG-MOBILE", "NG", "mtn nigeria%"),
    Spec("RU-HOME", "RU", "pjsc rostelecom%"),
    Spec("BR-HOME", "BR", "claro%"),
    Spec("US-HOME", "US", "comcast%"),
    Spec("CLOUD-SG", "SG", "amazon%", cloud=True),
    Spec("CLOUD-US", "US", "amazon%", cloud=True),
    Spec("HOSTING-NL", "NL", "digitalocean%"),
    Spec("HOSTING-RU", "RU", "%selectel%"),
    Spec("HOSTING-DE", "DE", "hetzner%"),
    Spec("VPN-SG", "SG", "m247%"),
    Spec("VPN-JP", "JP", "datacamp%"),
    Spec("VPN-US", "US", "datacamp%"),
    Spec("VPN-NL", "NL", "m247%"),
]


def load_ranges(ref_dir: Path) -> dict[str, np.ndarray]:
    """For each spec, up to 60 real IPv4 ranges (start, end) inside one owner and one country."""
    con = duckdb.connect()
    con.execute("SET enable_progress_bar = false")
    con.execute(f"""
        CREATE TABLE j AS
        SELECT ci.start_key, ci.end_key, ci.country, coalesce(ci.city, '') AS city, a.owner
        FROM (SELECT * FROM read_parquet('{(ref_dir / ip_lookup.CITY_PARQUET).as_posix()}') WHERE version = 4) ci
        ASOF JOIN (SELECT * FROM read_parquet('{(ref_dir / ip_lookup.ASN_PARQUET).as_posix()}') WHERE version = 4) a
          ON ci.start_key >= a.start_key
        WHERE ci.end_key <= a.end_key AND ci.end_key - ci.start_key >= 8""")
    con.execute(f"""
        CREATE TABLE jc AS
        SELECT j.* FROM j ASOF JOIN (SELECT * FROM read_parquet('{(ref_dir / ip_lookup.CLOUD_PARQUET).as_posix()}')
                                     WHERE version = 4) c ON j.start_key >= c.start_key
        WHERE j.end_key <= c.end_key""")
    out: dict[str, np.ndarray] = {}
    for spec in SPECS:
        rows = con.execute(
            f"SELECT start_key, end_key FROM {'jc' if spec.cloud else 'j'} WHERE country = ? AND owner ILIKE ? AND city ILIKE ? "
            "ORDER BY hash(start_key + ?) LIMIT 60",
            [spec.country, spec.owner, spec.city, SEED],
        ).fetchall()
        if not rows:
            raise SystemExit(f"No IP ranges found for {spec.name} ({spec.owner} in {spec.country})")
        out[spec.name] = np.array(rows, dtype=np.int64)
    return out


class IpTable:
    """Every IP used gets an index; rows store the index, not the string."""

    def __init__(self, ranges: dict[str, np.ndarray], tor_ips: list[str]) -> None:
        self.ranges = ranges
        self.tor = tor_ips
        self.ips: list[str] = []
        self.index: dict[str, int] = {}

    def add(self, ip: str) -> int:
        if ip not in self.index:
            self.index[ip] = len(self.ips)
            self.ips.append(ip)
        return self.index[ip]

    def new(self, name: str) -> int:
        if name == "TOR":
            return self.add(self.tor[int(rng.integers(len(self.tor)))])
        r = self.ranges[name]
        start, end = r[int(rng.integers(len(r)))]
        return self.add(str(ipaddress.IPv4Address(int(start) + int(rng.integers(1, end - start)))))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--full-csv", action="store_true", help="also write all 18.3M rows as CSV (~900 MB)")
    parser.add_argument("--out", default="mock", help="output folder (default: mock/)")
    args = parser.parse_args()
    settings = load_settings()
    out = Path(args.out)
    if not out.is_absolute():
        out = Path(__file__).resolve().parent.parent / out

    ip_lookup.refresh_if_old(
        settings.reference_dir,
        settings.ip_db_max_age_days,
        settings.ip_db_url_template,
        settings.cloud_range_urls,
        settings.tor_list_url,
        settings.download_timeout_seconds,
    )
    tor_file = settings.reference_dir / ip_lookup.TOR_FILE
    tor_ips = [line.strip() for line in tor_file.read_text(encoding="utf-8").splitlines() if "." in line]
    ipt = IpTable(load_ranges(settings.reference_dir), tor_ips)

    # Shared mobile pool: like carrier-grade NAT, one mobile IP serves many customers.
    mobile = ["MY-MOBILE-DIGI", "MY-MOBILE-MAXIS", "MY-MOBILE-UMOBILE", "MY-MOBILE-YES"]
    pool_size = 25_000
    pool_nets = rng.choice(len(mobile), size=pool_size, p=[0.4, 0.35, 0.15, 0.10])
    mobile_pool = np.array([ipt.new(mobile[int(b)]) for b in pool_nets])
    pool_w = 1.0 / np.arange(1, pool_size + 1) ** 0.6
    pool_w /= pool_w.sum()
    picks = rng.choice(pool_size, size=3_000_000, p=pool_w)
    pick_pos = [0]

    def busy_mobile_ip() -> int:
        pick_pos[0] = (pick_pos[0] + 1) % len(picks)
        return int(mobile_pool[picks[pick_pos[0]]])

    my_home = ["MY-HOME-TM", "MY-HOME-TM", "MY-HOME-TIME"]
    destinations = {  # country: (mobile network, second network, typical flight hours from KL)
        "SG": ("SG-MOBILE", "SG-HOME", 1.0),
        "TH": ("TH-MOBILE", "TH-HOME", 2.0),
        "ID": ("ID-MOBILE", "ID-MOBILE", 2.0),
        "JP": ("JP-MOBILE", "JP-HOME", 6.5),
        "SA": ("SA-MOBILE", "SA-MOBILE", 9.0),
        "AU": ("AU-MOBILE", "AU-MOBILE", 8.0),
        "GB": ("GB-HOME", "GB-HOME", 13.5),
    }
    dest_keys = list(destinations)
    dest_p = np.array([0.30, 0.18, 0.12, 0.10, 0.15, 0.08, 0.07])

    def dest_ip(country: str) -> int:
        first, second, _ = destinations[country]
        return ipt.new(second if rng.random() < 0.4 else first)

    user_ids = np.array([f"U{n:07d}" for n in rng.choice(np.arange(1, 9_999_999), size=N_USERS, replace=False)])
    persona_counts = {
        "traveller_flies": 1_800,
        "traveller_abroad": 1_200,
        "commuter_sg": 500,
        "vpn_user": 1_000,
        "attack_parallel_abroad": 150,
        "attack_impossible_travel": 100,
        "attack_tor": 40,
        "attack_proxy_rotation": 80,
        "attack_my_residential_proxy": 60,
    }
    persona = np.array(["normal"] * N_USERS, dtype=object)
    order = rng.permutation(N_USERS)
    pos = 0
    for name, count in persona_counts.items():
        persona[order[pos : pos + count]] = name
        pos += count

    # Credential stuffing: each attacker IP touches many normal users with a few rows.
    normal_idx = np.flatnonzero(persona == "normal")
    stuffers = [  # (network, victims, rows per victim (low, high), what it is)
        ("HOSTING-NL", 120, (1, 4), "credential stuffing from a Dutch hosting IP"),
        ("HOSTING-RU", 90, (1, 4), "credential stuffing from a Russian hosting IP"),
        ("CLOUD-US", 70, (1, 4), "credential stuffing from a US cloud IP"),
        ("VN-HOME", 80, (1, 4), "credential stuffing through a Vietnamese home IP"),
        ("CLOUD-SG", 60, (1, 4), "credential stuffing from a Singapore cloud IP"),
        ("BR-HOME", 60, (1, 4), "credential stuffing through a Brazilian home IP"),
        ("MY-HOME-TM", 45, (1, 4), "credential stuffing through one Malaysian home IP (residential proxy)"),
        ("HOSTING-DE", 30, (1, 2), "slow credential stuffing: one row per victim over the night"),
    ]
    stuff_victims: dict[int, list[tuple[int, int, int]]] = {}
    victim_pool = rng.permutation(normal_idx)
    vp = 0
    stuffer_ips = []
    for net, n_victims, (lo, hi), _ in stuffers:
        ip_i = ipt.new(net)
        stuffer_ips.append(ip_i)
        for u in victim_pool[vp : vp + n_victims]:
            stuff_victims.setdefault(int(u), []).append((ip_i, lo, hi))
        vp += n_victims

    weights = rng.lognormal(mean=0.0, sigma=1.1, size=N_USERS)
    s_user: list[int] = []
    s_start: list[float] = []
    s_dur: list[float] = []
    s_ip: list[int] = []
    s_fixed: list[int] = []

    def add_session(u: int, start: float, dur: float, ip: int, fixed: int = 0) -> None:
        s_user.append(u)
        s_start.append(min(max(start, 0.0), WINDOW_S - 1.0))
        s_dur.append(dur)
        s_ip.append(ip)
        s_fixed.append(fixed)

    def session_starts(n: int) -> np.ndarray:
        hours = rng.choice(14, size=n, p=HOUR_WEIGHTS / HOUR_WEIGHTS.sum())
        return hours * 3600 + rng.uniform(0, 3600, size=n)

    def my_ip(u_home: int | None, start: float) -> int:
        hour = (20 + int(start // 3600)) % 24
        at_home_hours = hour >= 20 or hour < 8
        if u_home is not None and rng.random() < (0.65 if at_home_hours else 0.35):
            return u_home
        return busy_mobile_ip()

    expected_rows = weights / weights.sum() * N_ROWS
    n_sess = np.clip(1 + rng.poisson(expected_rows / 60), 1, 25)
    notes: dict[int, str] = {}

    for u in range(N_USERS):
        p = persona[u]
        k = int(n_sess[u])
        starts = np.sort(session_starts(k))
        durs = np.clip(rng.exponential(480, size=k), 30, 3600)
        # One person, one session at a time: a session ends before the next one starts.
        durs = np.minimum(durs, np.maximum(np.append(np.diff(starts), WINDOW_S) - 5, 10))
        home = ipt.new(str(rng.choice(my_home))) if rng.random() < 0.65 else None

        if p == "traveller_flies":
            c = str(rng.choice(dest_keys, p=dest_p))
            gap = destinations[c][2] * 3600 + 2 * 3600  # flight + airport time
            low, high = -gap + 1800, WINDOW_S - gap - 1800
            depart = rng.uniform(low, max(high, low + 1))
            arrive = depart + gap
            for st, du in zip(starts, durs, strict=True):
                if depart <= st < arrive:  # nobody banks mid-flight: move the session after landing
                    st = rng.uniform(arrive, WINDOW_S)
                add_session(u, st, du, my_ip(home, st) if st < depart else dest_ip(c))
            notes[u] = f"flies to {c}, leaves {int(depart // 60)} min after 20:00, ~{gap / 3600:.1f} h gap"
        elif p == "traveller_abroad":
            c = str(rng.choice(dest_keys, p=dest_p))
            stay = dest_ip(c)
            for st, du in zip(starts, durs, strict=True):
                r = rng.random()
                ip = int(mobile_pool[rng.integers(pool_size)]) if r < 0.25 else (stay if r < 0.7 else dest_ip(c))
                add_session(u, st, du, ip)  # roaming phones keep a Malaysian IP; that is normal
            notes[u] = f"in {c} all window; some sessions on a Malaysian roaming IP"
        elif p == "commuter_sg":
            sg = ipt.new("SG-MOBILE")
            jb_home = ipt.new("MY-HOME-TM-JB")
            for st, du in zip(starts, durs, strict=True):
                add_session(u, st, du, sg if st >= 10.5 * 3600 else jb_home)  # crosses around 06:30
            notes[u] = "lives in Johor, works in Singapore; crosses around 06:30"
        elif p == "vpn_user":
            for st, du in zip(starts, durs, strict=True):
                vpn = ipt.new(str(rng.choice(["VPN-SG", "VPN-JP", "VPN-US", "VPN-NL"], p=[0.5, 0.2, 0.2, 0.1])))
                add_session(u, st, du, vpn if (home is None or rng.random() < 0.6) else home)
            notes[u] = "uses a commercial VPN; exit country changes"
        else:
            for st, du in zip(starts, durs, strict=True):
                add_session(u, st, du, my_ip(home, st))

        # Attacks are added on top of the customer's own normal activity.
        if p == "attack_parallel_abroad":
            net = ["VN-HOME", "NG-MOBILE", "US-HOME", "RU-HOME", "CLOUD-SG"][int(rng.integers(5))]
            ip = ipt.new(net)
            anchor = float(rng.choice(starts))
            for _ in range(int(rng.integers(1, 4))):
                add_session(u, anchor + rng.uniform(-1800, 1800), rng.uniform(60, 900), ip, int(rng.integers(3, 30)))
            notes[u] = f"attacker on {net} active while the customer is active in Malaysia"
        elif p == "attack_impossible_travel":
            net = ["GB-HOME", "US-HOME", "RU-HOME", "NG-MOBILE", "BR-HOME"][int(rng.integers(5))]
            anchor = float(rng.choice(starts))
            add_session(
                u, anchor + rng.uniform(900, 5400), rng.uniform(120, 900), ipt.new(net), int(rng.integers(5, 40))
            )
            notes[u] = f"attacker on {net} 15-90 min after a Malaysian session"
        elif p == "attack_tor":
            for _ in range(int(rng.integers(1, 3))):
                add_session(
                    u, float(session_starts(1)[0]), rng.uniform(60, 900), ipt.new("TOR"), int(rng.integers(5, 30))
                )
            notes[u] = "attacker through Tor"
        elif p == "attack_proxy_rotation":
            t0 = float(session_starts(1)[0])
            span = rng.uniform(1800, 7200)
            nets = ["VN-HOME", "NG-MOBILE", "US-HOME", "BR-HOME", "RU-HOME", "ID-MOBILE"]
            for _ in range(int(rng.integers(10, 41))):
                add_session(u, t0 + rng.uniform(0, span), 1.0, ipt.new(str(rng.choice(nets))), 1)
            notes[u] = "proxy rotation: many IPs and countries in one burst"
        elif p == "attack_my_residential_proxy":
            anchor = float(rng.choice(starts))
            add_session(
                u,
                anchor + rng.uniform(-1800, 1800),
                rng.uniform(120, 900),
                ipt.new("MY-HOME-TM"),
                int(rng.integers(5, 20)),
            )
            notes[u] = "attacker through a Malaysian home IP (residential proxy) while the customer is active"

        for ip_i, lo, hi in stuff_victims.get(u, []):
            add_session(u, float(rng.uniform(0, WINDOW_S)), rng.uniform(5, 120), ip_i, int(rng.integers(lo, hi)))

    s_user_a, s_start_a, s_dur_a = np.array(s_user), np.array(s_start), np.array(s_dur)
    s_ip_a, s_fixed_a = np.array(s_ip), np.array(s_fixed)

    # Rows: fixed rows for attack sessions, the rest shared out so the total is exactly N_ROWS.
    fixed_total = int(s_fixed_a.sum())
    base_rows = 1 + rng.multinomial(N_ROWS - fixed_total - N_USERS, weights / weights.sum())
    rows_per_session = s_fixed_a.copy()
    free_idx = np.flatnonzero(s_fixed_a == 0)
    free_sorted = free_idx[np.argsort(s_user_a[free_idx], kind="stable")]
    bounds = np.searchsorted(s_user_a[free_sorted], np.arange(N_USERS + 1))
    for u in range(N_USERS):
        idx = free_sorted[bounds[u] : bounds[u + 1]]
        w = s_dur_a[idx]
        rows_per_session[idx] = rng.multinomial(base_rows[u], w / w.sum())
    assert rows_per_session.sum() == N_ROWS

    row_session = np.repeat(np.arange(len(s_user_a)), rows_per_session)
    t = s_start_a[row_session] + rng.uniform(0, 1, size=N_ROWS) * s_dur_a[row_session]
    t = np.clip(t, 0, WINDOW_S - 1).astype(np.int64)
    sort = np.argsort(t, kind="stable")
    row_session, t = row_session[sort], t[sort]

    ts = np.datetime64(START, "s") + t.astype("timedelta64[s]")
    table = pa.table(
        {
            "event_time": pa.array(ts, pa.timestamp("s")),
            "user_id": pa.DictionaryArray.from_arrays(pa.array(s_user_a[row_session], pa.int32()), pa.array(user_ids)),
            "ip_address": pa.DictionaryArray.from_arrays(pa.array(s_ip_a[row_session], pa.int32()), pa.array(ipt.ips)),
        }
    )
    (out / "csv").mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out / "activity_20261222_2000_to_20261223_1000.parquet", compression="zstd")
    plain = table.cast(
        pa.schema([("event_time", pa.timestamp("s")), ("user_id", pa.string()), ("ip_address", pa.string())])
    )
    if args.full_csv:
        pacsv.write_csv(plain, out / "csv" / "activity_full.csv")

    stuffed = np.isin(np.arange(N_USERS), list(stuff_victims))
    label = np.where(np.char.startswith(persona.astype(str), "attack") | stuffed, "attack", "legit")
    sample = set(rng.choice(np.flatnonzero(persona == "normal"), 1_400, replace=False).tolist())
    for name in persona_counts:
        members = np.flatnonzero(persona == name)
        sample |= set(rng.choice(members, min(60, len(members)), replace=False).tolist())
    sample |= set(list(stuff_victims)[:60])
    mask = np.isin(s_user_a[row_session], np.array(sorted(sample)))
    pacsv.write_csv(plain.filter(pa.array(mask)), out / "csv" / "activity_sample_2000_users.csv")

    attack_types = []
    for u in range(N_USERS):
        kinds = [str(persona[u])] if str(persona[u]).startswith("attack") else []
        kinds += ["attack_credential_stuffing_victim"] * (u in stuff_victims)
        attack_types.append(";".join(kinds))
    pacsv.write_csv(
        pa.table(
            {
                "user_id": pa.array(user_ids),
                "label": pa.array(label),
                "persona": pa.array(persona.astype(str)),
                "attack_types": pa.array(attack_types),
                "note": pa.array([notes.get(u, "") for u in range(N_USERS)]),
                "rows": pa.array(np.bincount(s_user_a[row_session], minlength=N_USERS)),
            }
        ),
        out / "ground_truth_users.csv",
    )
    pacsv.write_csv(
        pa.table(
            {
                "ip_address": [ipt.ips[i] for i in stuffer_ips],
                "note": [f"{what}, {k} victims" for (_, k, _, what) in stuffers],
            }
        ),
        out / "ground_truth_attacker_ips.csv",
    )
    print(f"rows={N_ROWS:,} users={N_USERS:,} distinct_ips={len(ipt.ips):,} sessions={len(s_user_a):,}")
    print(
        f"attack users={int((label == 'attack').sum()):,}  sample users={len(sample):,}  sample rows={int(mask.sum()):,}"
    )
    print(f"written to {out}")


if __name__ == "__main__":
    main()
