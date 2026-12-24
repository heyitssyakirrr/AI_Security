# IP Watch

Finds MyPB accounts whose IP pattern suggests someone other than the customer may have used them, and explains
each one in plain words. Input: one log window with three columns, `event_time`, `user_id`, `ip_address`.
Runs on The Box with Qwen 3.5 4B on Lemonade. Same job pattern as Transaction ODD v3.

**The rule:** code works out only facts (from the log and published IP lists) and chooses which accounts to check;
the AI reads those facts, decides high or low risk and names the likely pattern; code checks every answer.

> Status: prototype, tested on **mock data only** (invented people, real IP ranges). "High risk" means the IP
> pattern fits someone other than the customer better; it does not confirm it, because the log has no login result.

## What it covers, and what it does not

| Covers | Does not cover |
|---|---|
| Accounts used from any IP outside Malaysia, at any time in the window | Someone else using the account from Malaysian networks (their IP looks like the customer's) |
| Accounts used through Tor or a published cloud range (AWS, Google Cloud) | Someone else using the account through a commercial VPN with no warning sign: it looks the same as the customer switching a VPN on and off, so it is reported as low risk. A roaming traveller cannot be told apart from two people either: too-fast changes with a Malaysian mobile network go to review |
| Accounts on an IP that many accounts used only briefly (the credential-stuffing trace), fast or slow within the window | Attacks spread over several nights, or over many IPs with 1 or 2 accounts each |
| | Whether a login succeeded, the device, or what was done in the account (not in the log) |
| | History: each window is judged on its own, so regular travellers are selected every day |
| | Other cloud providers (Azure, Alibaba, ...): not in the published lists used |

## How it works

```
 log window (18M rows)
   │
 JOB 1  PREPARE DATA (code, seconds)
   │  refresh the IP database if older than 7 days (DB-IP Lite, AWS/Google cloud ranges, Tor exit list)
   │  look up each distinct IP: country, network owner, Tor and cloud flags
   │  count per IP: accounts, brief accounts (3 events or fewer) and when they were seen
   │  flag an IP as "used briefly by many accounts": 5 or more brief accounts, at least 80% of its accounts
   │  choose accounts: an IP outside Malaysia · a Tor or cloud IP · a flagged IP
   │  write one facts-only card per account (~250 tokens), riskiest first
   │
 JOB 2  AI ANALYSIS (LLM, hours; stop and resume safe)
   │  4 at a time: travel check, 2-3 evidence facts, reason, pattern, risk (high / low), summary
   │  code checks every answer (fields, labels, pattern agrees with risk, every number in the card); one retry
   │  writes a user report per account
   │
 JOB 3  REPORT (code, seconds)
      results.csv / results.parquet, high_risk_accounts.csv, daily report (HTML)
```

**The card** (what the AI reads) holds only facts: each IP's country, network owner (ASN), times, events, how many
other accounts used it and the flags; the order of countries with the minutes between them. It holds no account
ID, no city or distance, and no guess such as "probably a VPN".

**The answer:**

| Field | Values |
|---|---|
| `travel_check` | for the change of country hardest to explain by travel: the network on each side and the typical travel time between the two countries. The travel time is the AI's general knowledge, not a fact from the log. |
| `travel_fit` | `fits`, `roaming possible`, `VPN or server`, `does not fit` or `one country` |
| `evidence` | 2 or 3 facts from the card |
| `reason` | one sentence |
| `pattern` | `travel`, `VPN or proxy`, `roaming or another person` or `possible unauthorised access` |
| `risk` | `high risk` or `low risk` |
| `summary` | one sentence |

**The bank's review rules** (chosen, not guessed by the AI):

| Situation | Pattern | Risk |
|---|---|---|
| Travel fits the times, or one country only, no warning sign | `travel` | low |
| VPN or hosting addresses, no warning sign | `VPN or proxy` | low |
| Too fast to travel, one side a Malaysian mobile network (one roaming phone or two people: cannot be told apart) | `roaming or another person` | high |
| A warning sign (Tor, cloud server, address shared by many quick logins), or too fast to travel otherwise | `possible unauthorised access` | high |

**Code checks** (one retry with the problems named): fields and values valid; pattern and risk agree; a too-fast
travel check is never low risk, needs two countries, and must not quote a gap longer than its own travel time;
"one country" matches the card; a warning sign means `possible unauthorised access`;
numbers in `summary` and `evidence` are on the card, and in `travel_check` and `reason` they are on the card or a
travel time ("about 17 hours by air"); no words such as "hacker". If the AI still breaks one of the review rules
after the retry, code sets the risk to high and notes it. An account the AI could not assess is shown as "not yet
assessed" and retried on the next run of job 2.

## Folders

```
ip_watch/
  jobs/        job1_prepare.py  job2_analyse_users.py  job3_report.py
  app/         config, ip_lookup, facts, cards, countries, llm_client, verdict, runs, reports/
  tools/       make_mock_data.py (mock log), make_test_set.py (fixed test set), evaluate.py (score against the mock)
  test/        pytest (no download or LLM needed)
  input/       put the window's log here (not in Git)
  reference/   the IP database, downloaded by job 1 (not in Git)
  output/      window=YYYYMMDD_HHMM/ job1/ job2/ job3/ logs/   (not in Git)
```

## Run on The Box (Windows, PowerShell)

### 1. One-time setup

1. Install Git and uv (if not there yet):
   ```powershell
   winget install --id Git.Git -e
   winget install --id astral-sh.uv -e
   ```
   Close and reopen PowerShell after installing.
2. Clone and install (uv also installs Python 3.11+ if needed):
   ```powershell
   cd C:\
   git clone https://github.com/heyitssyakirrr/AI_Security.git
   cd C:\AI_Security
   git checkout feature/ip-watch-v1     # until the pull request is merged into main
   uv sync --group dev --group mock
   ```
   Without uv: `python -m venv .venv`, then `.venv\Scripts\pip install -r requirements.txt`, and use
   `.venv\Scripts\python.exe` where the commands below say `uv run python`.
3. Settings: copy the example and check the LLM lines match Lemonade (address, model name).
   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```
4. Check Lemonade answers and the model name is right:
   ```powershell
   curl.exe http://localhost:13305/v1/models
   ```
5. Run the tests (seconds; no LLM needed):
   ```powershell
   uv run pytest -q
   ```

### 2. Make the mock log (first time only, about 1 minute)

Downloads the IP database (about 95 MB, once a week) and writes `mock/activity_20261222_2000_to_20261223_1000.parquet`.
```powershell
uv run --group mock python tools/make_mock_data.py
```

### 3. Test the AI on a fixed test set first

The same 182 accounts every time (about 20 of each kind in the mock), so a prompt change can be compared fairly.
```powershell
uv run python -m jobs.job1_prepare --input mock/activity_20261222_2000_to_20261223_1000.parquet
uv run python tools/make_test_set.py
uv run python -m jobs.job2_analyse_users --users mock/test_set.txt
uv run python tools/evaluate.py --users mock/test_set.txt
```
To check consistency, run job 2 again on the test set with `--redo` and compare the two results.

### 4. Run all accounts

```powershell
uv run python -m jobs.job2_analyse_users
uv run python -m jobs.job3_report
```
- Accounts already done are skipped, so job 2 can be stopped and run again. `JOB2_STOP_AT=09:00` in `.env` stops
  new accounts from starting after 09:00.
- While job 2 runs, another PowerShell window can run `uv run python -m jobs.job3_report --progress`.
- A daily report made before every account is assessed is labelled **Partial**.

### 5. Open the reports

```
output\window=20261222_2000\job3\daily_report.html        the daily report (links to every account report)
output\window=20261222_2000\job2\users\<user_id>.html     one page per selected account
output\window=20261222_2000\job3\results.csv              one row per selected account (Excel)
```

## Settings worth knowing (`.env`)

| Setting | Default | What it does |
|---|---|---|
| `IPW_BRIEF_TOUCH_ROWS` | 3 | An account is "brief" on an IP with this many events or fewer there |
| `IPW_SHARED_IP_MIN_USERS` | 5 | An IP is "used briefly by many accounts" with at least this many brief accounts ... |
| `IPW_SHARED_IP_MIN_BRIEF_SHARE` | 0.8 | ... that are at least this share of the IP's accounts |
| `LLM_CONCURRENCY` | 4 | Calls at a time. Measure 1, 2 and 4 on The Box: more is only faster if Lemonade serves calls in parallel |
| `LLM_THINKING_SWITCH` | fields | How thinking is turned off: `fields` for Lemonade, `tags` for LM Studio + Qwen 3 |
| `LLM_JSON_SCHEMA` | true | Constrained JSON output; set `false` if Lemonade rejects `response_format` |
| `JOB2_STOP_AT` | empty | `HH:MM`: no new account starts after this; run job 2 again later to finish |

On the first real window, look at the "IPs used briefly by many accounts" table in the daily report once. If it
lists Malaysian mobile IPs bunched at the start or end of the window, raise `IPW_SHARED_IP_MIN_USERS`.

## Open questions before real use

- What one "event" in the log is (a login, or any app action): the 3-events "brief" limit depends on it.
- The timezone of `event_time`: the reports say "log time" until it is confirmed.
- Whether failed logins are in the log.
- Who may open the output folder, and how long it is kept: it holds account IDs and IP addresses.

IP data: [DB-IP](https://db-ip.com) Lite (CC BY 4.0), AWS and Google Cloud published ranges, Tor Project exit list.
