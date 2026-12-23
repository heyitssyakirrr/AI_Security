"""Tests: IP keys and lookup, choosing users, cards, the answer checks, and the three jobs end to end."""

from __future__ import annotations

import json
import sys

import duckdb
import pytest

from app import cards, facts, ip_lookup, verdict
from app.llm_client import Reply

# --- IP keys and lookup --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ip",
    [
        "1.2.3.4",
        "255.255.255.255",
        "::ffff:8.8.8.8",
        "2001:db8::1",
        "2404:160:8000:1::",
        "fe80::",
        "::1",
        "2001:0db8:85a3:0000:0000:8a2e:0370:7334",
        "2001:e68:5000::1",
    ],
)
def test_sql_key_matches_python(ip):
    con = duckdb.connect()
    ip_lookup.add_macros(con)
    assert con.execute("SELECT ipw_version(ipw_clean(?)), ipw_key(ipw_clean(?))", [ip, ip]).fetchone() == tuple(
        ip_lookup.python_key(ip)
    )


@pytest.mark.parametrize("bad", ["bad", "300.1.1.1", "1.2.3", ""])
def test_bad_ips_have_no_key(bad):
    con = duckdb.connect()
    ip_lookup.add_macros(con)
    assert con.execute("SELECT ipw_key(ipw_clean(?))", [bad]).fetchone()[0] is None


def test_lookup(ref_dir):
    con = duckdb.connect()
    ip_lookup.add_macros(con)
    con.execute(
        "CREATE TABLE ips AS SELECT * FROM (VALUES ('13.228.9.9'), ('175.136.2.2'), ('185.220.100.250'),"
        " ('2001:e68:5000::1'), ('10.0.0.1')) v(ip)"
    )
    got = {r[0]: r for r in con.sql(ip_lookup.lookup_sql(ref_dir, "ips")).fetchall()}
    # (ip, version, country, region, city, lat, lon, asn, owner, cloud, tor)
    assert got["13.228.9.9"][2] == "SG" and got["13.228.9.9"][9] == "AWS EC2 ap-southeast-1"
    assert got["175.136.2.2"][8] == "TM TECHNOLOGY SERVICES SDN BHD" and got["175.136.2.2"][9] is None
    assert got["185.220.100.250"][10] is True
    assert got["2001:e68:5000::1"][2] == "MY"
    assert got["10.0.0.1"][2] is None  # private address: not found


# --- Choosing users -----------------------------------------------------------------------------


@pytest.fixture()
def chosen(settings):
    con = facts.connect()
    facts.load_and_lookup(con, facts.Source(settings.input_file), settings.reference_dir)
    facts.choose(con, settings, "window=test")
    facts.card_tables(con, settings)
    return con, dict(con.execute("SELECT u, reasons FROM chosen").fetchall())


def test_choose(chosen):
    _, reasons = chosen
    assert "U_NORMAL" not in reasons and "U_V6" not in reasons  # only normal Malaysian networks
    assert set(reasons["U_CLOUD"]) == {"cloud_or_tor", "foreign_ip"}
    assert reasons["U_TOR"] == ["cloud_or_tor", "foreign_ip"]
    assert reasons["U_TRAVEL"] == ["foreign_ip"]
    assert all("shared_minor_ip" in reasons[f"U_VICTIM{v:02d}"] for v in range(25))


def test_random_check_is_repeatable(settings):
    def pick(share: float) -> set[str]:
        con = facts.connect()
        facts.load_and_lookup(con, facts.Source(settings.input_file), settings.reference_dir)
        facts.choose(con, settings.__class__(**{**settings.__dict__, "random_check_share": share}), "window=x")
        return {u for u, r in con.execute("SELECT u, reasons FROM chosen").fetchall() if "random_check" in r}

    assert pick(1.0) == pick(1.0) == {"U_NORMAL", "U_V6"}
    assert pick(0.0) == set()


def test_timeline_and_card(chosen, settings):
    con, _ = chosen
    users = cards.load_facts(
        con,
        "(SELECT u AS user_id, reasons, priority, 1 AS events, 1 AS ips, 1 AS max_new_ips_in_hour FROM chosen)",
        "(SELECT u AS user_id, * EXCLUDE (u) FROM chosen_ips)",
        "(SELECT u AS user_id, * EXCLUDE (u) FROM stretches)",
    )
    cloud = users["U_CLOUD"]
    assert cloud.changes >= 50 and cloud.returns >= 40  # interleaved Malaysia / Singapore
    card = cards.build_card(cloud, (facts_t0(), facts_t0()), "MY", 3, 15, 12)
    assert "published cloud range: AWS EC2 ap-southeast-1" in card
    assert "Switches between countries: Malaysia and Singapore" in card
    travel = users["U_TRAVEL"]
    assert travel.changes == 1 and not travel.fastest["too_fast"]  # a long gap: a possible flight


def facts_t0():
    from conftest import T0

    return T0


# --- Answer checks ------------------------------------------------------------------------------

CARD = "Customer U1. Malaysia 20:45 to 21:16, 261 events -> then Singapore 12 min later, 471 km away (2355 km/h)."


def good(**over) -> dict:
    a = {
        "evidence": ["Singapore 12 min after Malaysia, 471 km away (2355 km/h)", "261 events in Malaysia"],
        "risk": "high risk",
        "summary": "Two countries 12 min apart.",
        "why_not_the_other": "Too fast for a plane.",
        "suggested_check": "Call the customer.",
    }
    return {**a, **over}


def test_numbers():
    assert verdict.numbers("1,180 km at 9:05 and 21:16, 2.50 h") == {"1180", "09:05", "21:16", "2.5"}


def test_checks_pass_and_fail():
    assert verdict.problems(verdict.normalise(good()), CARD) == []
    issues = verdict.problems(verdict.normalise(good(summary="Singapore 13 min later at 3000 km/h.")), CARD)
    assert issues and "13" in issues[0] and "3000" in issues[0]
    assert verdict.problems(verdict.normalise(good(risk="maybe")), CARD)


def test_parse_and_normalise():
    text = "<think>x</think>```json\n" + json.dumps(good(risk="HIGH", evidence="a; b")) + "\n```"
    data = verdict.normalise(verdict.parse(text))
    assert data["risk"] == "high risk" and data["evidence"] == ["a", "b"]
    assert verdict.parse("no json here") is None


class FakeClient:
    """Answers from a list, one per call."""

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def chat(self, system, user, *, think, schema, max_tokens):
        self.calls.append({"think": think, "user": user})
        return Reply(self.answers.pop(0), 0.1, 100, 50, "stop")


def test_retry_fixes_numbers():
    client = FakeClient([json.dumps(good(summary="Seen 99 times.")), json.dumps(good())])
    v = verdict.analyse(client, CARD, max_tokens=300, think_second_look=True, think_max_tokens=900)
    assert v.status == "ok" and v.retries == 1 and "99" in client.calls[1]["user"]


def test_unsure_gets_a_second_look_with_thinking():
    client = FakeClient([json.dumps(good(risk="unsure")), "<think>hmm</think>" + json.dumps(good(risk="low risk"))])
    v = verdict.analyse(client, CARD, max_tokens=300, think_second_look=True, think_max_tokens=900)
    assert v.risk == "low risk" and v.thinking_used and v.first_risk == "unsure" and client.calls[1]["think"]


def test_bad_json_twice_is_unsure_and_marked():
    v = verdict.analyse(
        FakeClient(["nope", "still nope"]), CARD, max_tokens=300, think_second_look=True, think_max_tokens=900
    )
    assert v.risk == "unsure" and v.status == "ai_failed"


# --- The three jobs end to end, with a fake LLM -------------------------------------------------


def test_jobs_end_to_end(settings, monkeypatch):
    from jobs import job1_prepare, job2_analyse_users, job3_report

    def fake_chat(self, system, user, *, think, schema, max_tokens):
        risk = "high risk" if "range: AWS" in user or "Tor exit list: 1" in user else "low risk"
        answer = good(risk=risk, evidence=["Fact one.", "Fact two."], summary="What happened.")
        return Reply(json.dumps(answer), 0.1, 100, 50, "stop")

    monkeypatch.setattr("app.llm_client.LlmClient.chat", fake_chat)
    for job in (job1_prepare, job2_analyse_users, job3_report):
        monkeypatch.setattr(sys, "argv", ["job"])
        job.main()
    out = next(settings.output_root.glob("window=*"))
    results = (out / "job3" / "results.csv").read_text(encoding="utf-8-sig")
    assert "U_CLOUD,high risk" in results and "U_TRAVEL,low risk" in results
    assert (out / "job3" / "daily_report.html").exists()
    assert (out / "job2" / "users" / "U_CLOUD.html").read_text(encoding="utf-8").count("HIGH RISK") >= 1
    # Re-running job 2 skips users already done.
    monkeypatch.setattr("app.llm_client.LlmClient.chat", lambda *a, **k: pytest.fail("called again"))
    monkeypatch.setattr(sys, "argv", ["job"])
    job2_analyse_users.main()
    # Logs never contain user IDs.
    assert not any("U_CLOUD" in p.read_text(encoding="utf-8") for p in out.glob("logs/*.log"))


def test_env_file_comments(tmp_path, monkeypatch):
    from app.config import load_settings

    for key in ("LLM_MODEL", "IPW_RANDOM_CHECK_SHARE", "JOB2_STOP_AT"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        'LLM_MODEL="Qwen # 4B"   # a comment\nIPW_RANDOM_CHECK_SHARE=0.05   # 5%\nJOB2_STOP_AT=\n', encoding="utf-8"
    )
    s = load_settings(env)
    assert s.llm_model == "Qwen # 4B" and s.random_check_share == 0.05 and s.job2_stop_at == ""


def test_travel_time_rule():
    assert cards.travel_minutes(300) == 140  # KL to Singapore: plane 20 min + 2 h at airports
    assert cards.travel_minutes(25) == 15  # Johor Bahru to Singapore by road
    assert cards.too_fast({"gap_min": 40, "km": 300}) and not cards.too_fast({"gap_min": 150, "km": 300})


def test_owner_words():
    cards.configure(("digi", "maxis"), ("digitalocean", "m247"))
    assert cards.is_home_mobile({"owner": "DiGi Telecommunications Sdn Bhd.", "country": "MY"}, "MY")
    assert not cards.is_home_mobile({"owner": "DigitalOcean, LLC", "country": "MY"}, "MY")
    assert cards.is_hosting({"owner": "DigitalOcean, LLC", "cloud": None})


def test_nested_cloud_ranges_merge():
    rows = [(4, 100, 1000, "big"), (4, 200, 300, "nested"), (4, 2000, 2100, "other")]
    assert ip_lookup._merge(rows) == [(4, 100, 1000, "big"), (4, 2000, 2100, "other")]


def test_env_example_loads(tmp_path, monkeypatch):
    from pathlib import Path

    from app.config import load_settings
    from jobs.job2_analyse_users import stop_time

    for key in list(__import__("os").environ):
        if key.startswith(("IPW_", "LLM_", "JOB2_")):
            monkeypatch.delenv(key)
    s = load_settings(Path(__file__).resolve().parent.parent / ".env.example")
    assert s.job2_stop_at == "" and stop_time(s, __import__("datetime").datetime.now()) is None
    assert s.llm_model == "Qwen3.5-4B-GGUF" and s.input_file.name == "activity.parquet"


def test_user_file_is_safe():
    from app import runs

    assert runs.user_file("U0011184") == "U0011184"
    assert runs.user_file("ABC/../x:1").startswith("u_") and "/" not in runs.user_file("a/b")


def test_failed_verdict_is_retried_on_resume(tmp_path):
    from app import runs

    runs.write_json(tmp_path / "U1.json", {"card_sha": runs.card_sha("card"), "status": "ai_failed"})
    runs.write_json(tmp_path / "U2.json", {"card_sha": runs.card_sha("card"), "status": "ok"})
    assert runs.verdict_for(tmp_path, "U1", "card", retry_failed=True) is None
    assert runs.verdict_for(tmp_path, "U1", "card")["status"] == "ai_failed"  # reports still show it
    assert runs.verdict_for(tmp_path, "U2", "card", retry_failed=True)["status"] == "ok"


def test_llm_non_json_is_an_llm_error(monkeypatch, settings):
    import io

    from app.llm_client import LlmClient, LlmError

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    client = LlmClient(settings)
    monkeypatch.setattr(client._opener, "open", lambda *a, **k: Resp(b"<html>proxy error</html>"))
    with pytest.raises(LlmError):
        client.chat("s", "u", think=False, schema=None, max_tokens=5)


def test_explained_fast_changes():
    cards.configure(("digi",), ("datacamp",))
    by_ip = {
        "a": {"ip": "a", "owner": "Datacamp Limited", "country": "NL", "cloud": None},
        "b": {"ip": "b", "owner": "Datacamp Limited", "country": "US", "cloud": None},
        "c": {"ip": "c", "owner": "DiGi Telecommunications", "country": "MY", "cloud": None},
        "d": {"ip": "d", "owner": "Telekom Indonesia", "country": "ID", "cloud": None},
        "e": {"ip": "e", "owner": "TM Net", "country": "MY", "cloud": None},
    }
    assert "VPN" in cards.explained({"last_ip": "a", "next_first_ip": "b"}, by_ip, "MY")
    assert "roaming" in cards.explained({"last_ip": "c", "next_first_ip": "d"}, by_ip, "MY")
    assert cards.explained({"last_ip": "e", "next_first_ip": "d"}, by_ip, "MY") is None
