"""Tests: IP keys and lookup, choosing accounts, cards, the answer checks, and the three jobs end to end."""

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


def test_nested_cloud_ranges_merge():
    rows = [(4, 100, 1000, "big"), (4, 200, 300, "nested"), (4, 2000, 2100, "other")]
    assert ip_lookup._merge(rows) == [(4, 100, 1000, "big"), (4, 2000, 2100, "other")]


# --- Choosing accounts --------------------------------------------------------------------------


@pytest.fixture()
def chosen(settings):
    con = facts.connect()
    facts.load_and_lookup(con, facts.Source(settings.input_file), settings.reference_dir)
    facts.choose(con, settings)
    facts.card_tables(con, settings)
    return con, dict(con.execute("SELECT u, reasons FROM chosen").fetchall())


def test_choose(chosen):
    _, reasons = chosen
    for user in ("U_NORMAL", "U_V6", *(f"U_MOB{m}" for m in range(10))):
        assert user not in reasons  # only Malaysian networks, no flag
    assert reasons["U_CLOUD"] == ["cloud_or_tor", "foreign_ip"]
    assert reasons["U_TOR"] == ["cloud_or_tor", "foreign_ip"]
    assert reasons["U_TRAVEL"] == ["foreign_ip"]
    assert all(reasons[f"U_VICTIM{v:02d}"] == ["shared_brief_ip", "foreign_ip"] for v in range(25))


def test_shared_ip_rule(chosen):
    con, reasons = chosen
    stats = {r[0]: r[1:] for r in con.execute("SELECT ip, users, brief_users, shared_brief FROM ip_stats").fetchall()}
    # 27 accounts, 26 brief (one with no other activity that night): flagged
    assert stats["188.166.66.66"] == (27, 26, True)
    assert "shared_brief_ip" in reasons["U_ONLYVICTIM"]
    # the one account that used it normally is not flagged for it (chosen only for the foreign IP)
    assert reasons["U_HEAVY"] == ["foreign_ip"]
    heavy = con.execute("SELECT shared_brief FROM chosen_ips WHERE u = 'U_HEAVY'").fetchone()
    assert heavy == (False,)
    # a busy mobile IP: 6 brief accounts, but only 60% of its 10 accounts: not flagged
    assert stats["113.210.7.7"] == (10, 6, False)


def test_card_has_facts_only(chosen):
    con, _ = chosen
    users = cards.load_facts(
        con,
        "(SELECT u AS user_id, reasons, priority, 1 AS events, 1 AS ips FROM chosen)",
        "(SELECT u AS user_id, * EXCLUDE (u) FROM chosen_ips)",
        "(SELECT u AS user_id, * EXCLUDE (u) FROM stretches)",
    )
    window = (facts_t0(), facts_t0())
    cloud = users["U_CLOUD"]
    assert cloud.changes >= 50  # interleaved Malaysia / Singapore
    card = cards.build_card(cloud, window, "MY", 3, 15, 12)
    assert "in a published cloud range (AWS EC2 ap-southeast-1)" in card
    assert "Flags: Tor exit IPs: 0; published cloud IPs: 1" in card
    victim = cards.build_card(users["U_VICTIM03"], window, "MY", 3, 15, 12)
    assert "flagged: used briefly by many accounts" in victim and "seen between 23:00 and 23:30" in victim
    assert "U_VICTIM03" not in victim  # the account ID is not sent to the AI
    for guess in ("VPN", "roaming", "TOO FAST", "explained", "normal", "km"):
        assert guess not in card and guess not in victim
    travel = users["U_TRAVEL"]
    assert travel.changes == 1 and travel.shortest_gap["gap_min"] > 800  # a long gap, judged by the AI


def facts_t0():
    from conftest import T0

    return T0


def test_country_names():
    from app.countries import country_name

    assert country_name("MY") == "Malaysia" and country_name("XK") == "Kosovo"
    assert country_name("??") == country_name(None) == "unknown country" and country_name("QQ") == "QQ"


# --- Answer checks ------------------------------------------------------------------------------

CARD = "Malaysia 20:45 to 21:16, 261 events on 1 IP\n- Singapore 21:28 to 21:40, 30 events (12 min after the previous)"


def good(**over) -> dict:
    a = {
        "travel_check": "Malaysia to Singapore is about 1 hour by air; 12 min is too short for operator networks.",
        "travel_fit": "does not fit",
        "evidence": ["Singapore 12 min after Malaysia", "261 events in Malaysia"],
        "reason": "Two countries 12 min apart.",
        "pattern": "possible unauthorised access",
        "risk": "high risk",
        "summary": "Used in Malaysia, then in Singapore 12 min later.",
    }
    return {**a, **over}


def test_numbers():
    assert verdict.numbers("1,180 km at 9:05 and 21:16, 2.50 h") == {"1180", "09:05", "21:16", "2.5"}


def test_checks_pass_and_fail():
    assert verdict.problems(verdict.normalise(good()), CARD) == []
    issues = verdict.problems(verdict.normalise(good(summary="Singapore 13 min later, 3000 km away.")), CARD)
    assert issues and "13" in issues[0] and "3000" in issues[0]
    assert verdict.problems(verdict.normalise(good(risk="unsure")), CARD)
    assert verdict.problems(verdict.normalise(good(pattern="burglary")), CARD)


def test_travel_check_numbers_may_reach_the_reason_only():
    check = "Malaysia to the United States is about 17 hours by air; 12 min does not fit."
    assert verdict.problems(verdict.normalise(good(travel_check=check, reason="17 hours, not 12 min.")), CARD) == []
    issues = verdict.problems(verdict.normalise(good(travel_check=check, summary="A 17 hour flight.")), CARD)
    assert issues and "17" in issues[0]  # the summary holds facts from the log only
    assert verdict.problems(verdict.normalise(good(travel_check="")), CARD) == ["travel_check is empty"]


def test_too_fast_to_travel_is_never_low_risk():
    issues = verdict.problems(verdict.normalise(good(pattern="travel", risk="low risk")), CARD)
    assert issues and "too fast to travel" in issues[0]  # its own check said the trip is impossible
    roaming = good(travel_fit="roaming possible", pattern="roaming or another person", risk="high risk")
    assert verdict.problems(verdict.normalise(roaming), CARD) == []  # roaming cannot be confirmed: reviewed
    assert verdict.problems(verdict.normalise({**roaming, "risk": "low risk"}), CARD)
    assert verdict.problems(verdict.normalise(good(travel_fit="fits", pattern="travel", risk="low risk")), CARD) == []
    assert verdict.problems(verdict.normalise(good(travel_fit="Does Not Fit")), CARD) == []  # case is fixed
    assert verdict.problems(verdict.normalise(good(travel_fit="maybe")), CARD)
    # "one country" must match the card's country count.
    two = "Events: 291 from 2 IPs in 2 countries: Malaysia 261, Singapore 30.\n" + CARD
    one = "Events: 291 from 2 IPs in 1 country: Malaysia 291.\n" + CARD
    single = good(travel_fit="one country", pattern="travel", risk="low risk")
    issues = verdict.problems(verdict.normalise(single), two)
    assert issues == ["the facts show 2 countries, so travel_fit cannot be 'one country'"]
    assert verdict.problems(verdict.normalise(single), one) == []


def test_a_too_fast_check_must_agree_with_its_own_numbers():
    card = "Events: 603 from 2 IPs in 2 countries\n- Singapore 07:25 to 09:49 (397 min after the previous country)"
    roam = good(travel_fit="roaming possible", pattern="roaming or another person", risk="high risk")
    slow = "Malaysia to Singapore took 397 minutes, too fast for travel (about 1 hour by air)."
    issues = verdict.problems(verdict.normalise({**roam, "travel_check": slow}), card)
    assert any("gap of 397 min and a travel time of about 60 min" in x for x in issues)
    fast = "Malaysia to Singapore took 397 minutes; a flight to there takes about 8-9 hours."  # its numbers agree
    assert not any(
        "the gap is longer" in x for x in verdict.problems(verdict.normalise({**roam, "travel_check": fast}), card)
    )
    one = "Events: 40 from 2 IPs in 1 country: Indonesia 40.\n" + CARD
    issues = verdict.problems(verdict.normalise(roam), one)
    assert "the facts show one country only, so travel_fit is 'one country'" in issues


def test_a_warning_sign_means_high_risk():
    vpn = good(travel_fit="VPN or server", pattern="VPN or proxy", risk="low risk")
    flags = "\nFlags: Tor exit IPs: 0; published cloud IPs: {}; IPs used briefly by many accounts: 0"
    assert verdict.problems(verdict.normalise(vpn), CARD + flags.format(0)) == []
    issues = verdict.problems(verdict.normalise(vpn), CARD + flags.format(1))
    assert len(issues) == 1 and "a cloud IP, a warning sign" in issues[0] and "risk is high" in issues[0]
    # High risk is not enough: with a warning sign the pattern is not "roaming or another person" either.
    roaming = good(travel_fit="roaming possible", pattern="roaming or another person", risk="high risk")
    assert verdict.problems(verdict.normalise(roaming), CARD + flags.format(1))


def test_review_rules_hold_even_if_the_ai_disagrees_twice():
    flags = "\nFlags: Tor exit IPs: 1; published cloud IPs: 0; IPs used briefly by many accounts: 0"
    vpn = json.dumps(good(travel_fit="VPN or server", pattern="VPN or proxy", risk="low risk"))
    v = verdict.analyse(FakeClient([vpn, vpn]), CARD + flags, max_tokens=300)
    assert (v.risk, v.pattern, v.status) == ("high risk", "possible unauthorised access", "checks_failed")
    assert "set to high risk by rule: the facts show a Tor IP" in v.check_note
    roam = json.dumps(good(travel_fit="roaming possible", pattern="travel", risk="low risk"))
    v = verdict.analyse(FakeClient([roam, roam]), CARD, max_tokens=300)
    assert (v.risk, v.pattern) == ("high risk", "roaming or another person")


def test_travel_check_numbers_are_checked_too():
    ok = "Malaysia to Singapore takes about 1-1.5 hours by air, or 30 minutes by road; 12 min is too fast."
    assert verdict.problems(verdict.normalise(good(travel_check=ok, reason="About 1.5 hours, not 12 min.")), CARD) == []
    made_up = "Singapore came 5 min after Malaysia, too fast."  # the card says 12 min
    issues = verdict.problems(verdict.normalise(good(travel_check=made_up, reason="Only 5 min apart.")), CARD)
    assert issues and "5" in issues[0]


def test_pattern_and_risk_must_agree():
    assert verdict.problems(verdict.normalise(good(pattern="travel", travel_fit="fits")), CARD)  # needs low risk
    assert verdict.problems(verdict.normalise(good(risk="low risk")), CARD)  # unauthorised access needs high
    vpn = good(travel_fit="VPN or server", pattern="vpn or proxy", risk="low risk")  # case is fixed
    assert verdict.problems(verdict.normalise(vpn), CARD) == []
    assert verdict.problems(verdict.normalise({**vpn, "risk": "high risk"}), CARD)  # VPN alone is low risk


def test_no_hacker_words():
    issues = verdict.problems(verdict.normalise(good(reason="A hacker in Singapore.")), CARD)
    assert issues and "hacker" in issues[-1]


def test_parse_and_normalise():
    text = "<think>x</think>```json\n" + json.dumps(good(risk="HIGH", evidence="a; b")) + "\n```"
    data = verdict.normalise(verdict.parse(text))
    assert data["risk"] == "high risk" and data["evidence"] == ["a", "b"]
    assert verdict.parse("no json here") is None


class FakeClient:
    """Answers from a list, one per call."""

    def __init__(self, answers, finish="stop"):
        self.answers, self.calls, self.finish = list(answers), [], finish

    def chat(self, system, user, *, think, schema, max_tokens):
        self.calls.append({"think": think, "user": user})
        return Reply(self.answers.pop(0), 0.1, 100, 50, self.finish)


def test_retry_fixes_numbers():
    client = FakeClient([json.dumps(good(summary="Seen 99 times.")), json.dumps(good())])
    v = verdict.analyse(client, CARD, max_tokens=300)
    assert v.status == "ok" and v.retries == 1 and "99" in client.calls[1]["user"]
    assert not any(c["think"] for c in client.calls)  # thinking is never used


def test_bad_json_twice_is_not_assessed():
    v = verdict.analyse(FakeClient(["nope", "still nope"]), CARD, max_tokens=300)
    assert v.risk == "not assessed" and v.status == "ai_failed"


def test_cut_off_answer_is_named():
    v = verdict.analyse(FakeClient(['{"evid', '{"evid'], finish="length"), CARD, max_tokens=10)
    assert v.status == "ai_failed" and "cut off" in v.check_note[0]


# --- The three jobs end to end, with a fake LLM -------------------------------------------------


def test_jobs_end_to_end(settings, monkeypatch):
    from jobs import job1_prepare, job2_analyse_users, job3_report

    def fake_chat(self, system, user, *, think, schema, max_tokens):
        flagged = "published cloud range" in user or "Tor exit IPs: 1" in user or "flagged:" in user
        answer = good(
            risk="high risk" if flagged else "low risk",
            pattern="possible unauthorised access" if flagged else "travel",
            travel_fit="one country" if " in 1 countr" in user else "does not fit" if flagged else "fits",
            travel_check="The flight between the two countries takes about 3 hours.",
            evidence=["Fact one.", "Fact two."],
            reason="Why.",
            summary="What happened.",
        )
        return Reply(json.dumps(answer), 0.1, 100, 50, "stop")

    monkeypatch.setattr("app.llm_client.LlmClient.chat", fake_chat)
    for job in (job1_prepare, job2_analyse_users, job3_report):
        monkeypatch.setattr(sys, "argv", ["job"])
        job.main()
    out = next(settings.output_root.glob("window=*"))
    results = (out / "job3" / "results.csv").read_text(encoding="utf-8-sig")
    assert "U_CLOUD,high risk,possible unauthorised access" in results and "U_TRAVEL,low risk,travel" in results
    assert "checks_failed" not in results  # every fake answer passed the checks first time
    assert "U_VICTIM00,high risk" in (out / "job3" / "high_risk_accounts.csv").read_text(encoding="utf-8-sig")
    daily = (out / "job3" / "daily_report.html").read_text(encoding="utf-8")
    assert (
        "Shared addresses with many short logins (1)" in daily and "188.166.66.66" in daily and "Partial" not in daily
    )
    page = (out / "job2" / "users" / "U_CLOUD.html").read_text(encoding="utf-8")
    assert "HIGH RISK" in page and "Internet addresses" in page and "AI assessment" in page
    assert (out / "job2" / "job2_summary.json").exists()  # the whole queue is done
    # Re-running job 2 skips accounts already done.
    monkeypatch.setattr("app.llm_client.LlmClient.chat", lambda *a, **k: pytest.fail("called again"))
    monkeypatch.setattr(sys, "argv", ["job"])
    job2_analyse_users.main()
    # Job 3 reports saved answers even after a prompt change (job 2 decides what to ask again).
    monkeypatch.setattr("app.verdict.PROMPT_VERSION", "a-newer-prompt")
    job3_report.main()
    assert "U_CLOUD,high risk" in (out / "job3" / "results.csv").read_text(encoding="utf-8-sig")
    # Logs never contain account IDs.
    assert not any("U_CLOUD" in p.read_text(encoding="utf-8") for p in out.glob("logs/*.log"))


def test_partial_report_is_labelled(settings, monkeypatch):
    from jobs import job1_prepare, job2_analyse_users, job3_report

    monkeypatch.setattr(
        "app.llm_client.LlmClient.chat",
        lambda self, system, user, **k: Reply(json.dumps(good(pattern="travel", risk="low risk")), 0.1, 1, 1, "stop"),
    )
    for job, argv in ((job1_prepare, []), (job2_analyse_users, ["--limit", "3"]), (job3_report, [])):
        monkeypatch.setattr(sys, "argv", ["job", *argv])
        job.main()
    out = next(settings.output_root.glob("window=*"))
    assert "Partial" in (out / "job3" / "daily_report.html").read_text(encoding="utf-8")
    assert not (out / "job2" / "job2_summary.json").exists()  # only part of the queue: not "finished"
    assert json.loads((out / "job3" / "job3_summary.json").read_text(encoding="utf-8"))["partial"] is True


# --- Settings and plumbing ----------------------------------------------------------------------


def test_env_file_comments(tmp_path, monkeypatch):
    from app.config import load_settings

    for key in ("LLM_MODEL", "IPW_SHARED_IP_MIN_USERS", "JOB2_STOP_AT"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        'LLM_MODEL="Qwen # 4B"   # a comment\nIPW_SHARED_IP_MIN_USERS=7   # seven\nJOB2_STOP_AT=\n', encoding="utf-8"
    )
    s = load_settings(env)
    assert s.llm_model == "Qwen # 4B" and s.shared_ip_min_users == 7 and s.job2_stop_at == ""


def test_env_example_loads(monkeypatch):
    from pathlib import Path

    from app.config import load_settings
    from jobs.job2_analyse_users import stop_time

    for key in list(__import__("os").environ):
        if key.startswith(("IPW_", "LLM_", "JOB2_")):
            monkeypatch.delenv(key)
    s = load_settings(Path(__file__).resolve().parent.parent / ".env.example")
    assert s.job2_stop_at == "" and stop_time(s, __import__("datetime").datetime.now()) is None
    assert s.llm_model == "Qwen3.5-4B-GGUF" and s.input_file.name == "activity.parquet"
    assert s.shared_ip_min_users == 5 and s.shared_ip_min_brief_share == 0.8


def test_user_file_is_safe():
    from app import runs

    assert runs.user_file("U0011184") == "U0011184"
    assert runs.user_file("ABC/../x:1").startswith("u_") and "/" not in runs.user_file("a/b")


def test_paths_with_an_apostrophe(tmp_path):
    from app import runs

    folder = tmp_path / "O'Neil"
    folder.mkdir()
    con = duckdb.connect()
    con.execute(f"COPY (SELECT 1 AS x) TO {runs.sql_path(folder / 'a.parquet')} (FORMAT parquet)")
    assert con.execute(f"SELECT x FROM {runs.parquet_sql(folder / 'a.parquet')}").fetchone() == (1,)


def test_failed_verdict_is_retried_on_resume(tmp_path):
    from app import runs

    runs.write_json(tmp_path / "U1.json", {"card_sha": runs.card_sha("card"), "status": "ai_failed"})
    runs.write_json(tmp_path / "U2.json", {"card_sha": runs.card_sha("card"), "status": "ok"})
    assert runs.verdict_for(tmp_path, "U1", "card", retry_failed=True) is None
    assert runs.verdict_for(tmp_path, "U1", "card")["status"] == "ai_failed"  # reports still show it
    assert runs.verdict_for(tmp_path, "U2", "card", retry_failed=True)["status"] == "ok"


def test_a_new_prompt_means_asking_again(tmp_path):
    from app import runs

    runs.write_json(tmp_path / "U1.json", {"card_sha": runs.card_sha("card"), "status": "ok", "prompt_version": "v1"})
    assert runs.verdict_for(tmp_path, "U1", "card", prompt_version="v1")["status"] == "ok"
    assert runs.verdict_for(tmp_path, "U1", "card", prompt_version="v2") is None


def test_a_new_model_means_asking_again(tmp_path):
    from app import runs

    runs.write_json(tmp_path / "U1.json", {"card_sha": runs.card_sha("card"), "status": "ok", "model": "small"})
    assert runs.verdict_for(tmp_path, "U1", "card", model="small")["status"] == "ok"
    assert runs.verdict_for(tmp_path, "U1", "card", model="big") is None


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
