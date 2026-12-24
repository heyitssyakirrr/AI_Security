"""A tiny IP database and log, so tests need no download and no LLM."""

from __future__ import annotations

import gzip
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import ip_lookup
from app.config import load_settings

CITY = """0.0.0.0,0.255.255.255,ZZ,ZZ,,,0,0
13.228.0.0,13.228.255.255,AS,SG,,Singapore,1.35,103.82
60.48.0.0,60.48.255.255,AS,MY,Johor,Johor Bahru,1.49,103.74
113.210.0.0,113.210.255.255,AS,MY,Kuala Lumpur,Kuala Lumpur,3.14,101.69
175.136.0.0,175.137.255.255,AS,MY,Kuala Lumpur,Kuala Lumpur,3.14,101.69
185.220.100.0,185.220.100.255,EU,DE,Hesse,Frankfurt,50.11,8.68
188.166.0.0,188.166.255.255,EU,NL,North Holland,Amsterdam,52.37,4.9
2001:e68::,2001:e68:ffff:ffff:ffff:ffff:ffff:ffff,AS,MY,Kuala Lumpur,Kuala Lumpur,3.14,101.69
"""
ASN = """13.228.0.0,13.228.255.255,16509,"Amazon.com, Inc."
60.48.0.0,60.48.255.255,4788,TM TECHNOLOGY SERVICES SDN BHD
113.210.0.0,113.210.255.255,4818,"DiGi Telecommunications Sdn Bhd., Digi Internet Exchange"
175.136.0.0,175.137.255.255,4788,TM TECHNOLOGY SERVICES SDN BHD
185.220.100.0,185.220.100.255,205100,F3 Netze e.V.
188.166.0.0,188.166.255.255,14061,"DigitalOcean, LLC"
2001:e68::,2001:e68:ffff:ffff:ffff:ffff:ffff:ffff,4788,TM TECHNOLOGY SERVICES SDN BHD
"""
AWS = (
    '{"prefixes": [{"ip_prefix": "13.228.0.0/16", "region": "ap-southeast-1", "service": "EC2"}], "ipv6_prefixes": []}'
)
TOR = "185.220.100.250\n"


@pytest.fixture(scope="session")
def ref_dir(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("reference")
    for name, text in (("dbip-city-lite-2026-12.csv.gz", CITY), ("dbip-asn-lite-2026-12.csv.gz", ASN)):
        with gzip.open(folder / name, "wt", encoding="utf-8") as out:
            out.write(text)
    (folder / ip_lookup.AWS_FILE).write_text(AWS, encoding="utf-8")
    (folder / ip_lookup.TOR_FILE).write_text(TOR, encoding="utf-8")
    ip_lookup.prepare(folder, "2026-12")
    return folder


T0 = datetime(2026, 12, 22, 20, 0)


def rows_for_log() -> list[tuple[datetime, str, str]]:
    """A small window: a normal account, a cloud IP alongside Malaysia, a traveller, 25 stuffing victims (plus one
    with no other activity), a busy mobile IP, a Tor user, an IPv6 account."""
    rows = []
    for i in range(40):  # normal: home + phone, all Malaysia
        rows.append((T0 + timedelta(minutes=10 * i), "U_NORMAL", "175.136.1.1" if i % 2 else "113.210.5.5"))
    for i in range(30):  # takeover: Malaysia home and a Singapore cloud IP at the same time
        rows.append((T0 + timedelta(minutes=60 + i), "U_CLOUD", "175.136.2.2"))
        rows.append((T0 + timedelta(minutes=60 + i, seconds=20), "U_CLOUD", "13.228.9.9"))
    for i in range(10):  # traveller: KL evening, Netherlands next morning (long gap)
        rows.append((T0 + timedelta(minutes=5 * i), "U_TRAVEL", "175.136.3.3"))
        rows.append((T0 + timedelta(hours=15, minutes=5 * i), "U_TRAVEL", "188.166.1.1"))
    for v in range(25):  # credential stuffing: one IP, 1 row per victim, each victim also has normal rows
        user = f"U_VICTIM{v:02d}"
        for i in range(5):
            rows.append((T0 + timedelta(minutes=30 * i), user, f"175.137.{v}.{i + 1}"))
        rows.append((T0 + timedelta(hours=3, minutes=v), user, "188.166.66.66"))
    # a victim the customer did not use that night: its only activity is on the stuffing IP
    rows.append((T0 + timedelta(hours=3, minutes=30), "U_ONLYVICTIM", "188.166.66.66"))
    for i in range(10):  # an ordinary customer who used the same IP normally: not one of the brief accounts
        rows.append((T0 + timedelta(hours=4, minutes=i), "U_HEAVY", "188.166.66.66"))
    for m in range(10):  # a busy Malaysian mobile IP: 6 of 10 accounts brief (60%): normal, not flagged
        for i in range(2 if m < 6 else 12):
            rows.append((T0 + timedelta(minutes=5 * i + m), f"U_MOB{m}", "113.210.7.7"))
    rows.append((T0 + timedelta(hours=1), "U_TOR", "185.220.100.250"))
    rows.append((T0 + timedelta(hours=2), "U_TOR", "175.136.4.4"))
    rows.append((T0 + timedelta(hours=2, minutes=1), "U_V6", "2001:e68:5000::1"))
    return rows


@pytest.fixture()
def log_file(tmp_path) -> Path:
    path = tmp_path / "activity.csv"
    lines = ["event_time,user_id,ip_address"] + [f"{t:%Y-%m-%d %H:%M:%S},{u},{ip}" for t, u, ip in rows_for_log()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture()
def settings(ref_dir, tmp_path, monkeypatch, log_file):
    monkeypatch.setenv("IPW_REFERENCE_DIR", str(ref_dir))
    monkeypatch.setenv("IPW_OUTPUT_ROOT", str(tmp_path / "output"))
    monkeypatch.setenv("IPW_INPUT_FILE", str(log_file))
    return load_settings(env_file=tmp_path / "none.env")
