# IP Watch

Finds MyPB accounts whose IP pattern suggests someone else is using them, and explains each one.
Input: one log window with three columns, `event_time`, `user_id`, `ip_address`.
Runs on The Box with Qwen 3.5 4B on Lemonade. Same job pattern as Transaction ODD v3.

**The rule:** code finds the facts and chooses who to check; the LLM judges each chosen user and explains why.
Every number the LLM writes is checked against the facts.

> Status: prototype, tested on **mock data only** (invented people, real IP ranges). "High risk" means the IP
> pattern does not fit one real customer; it does not confirm a takeover, because the log has no login result.

## How it works

```
 log window (18M rows)
   │
 JOB 1  PREPARE DATA (code, ~20 s)
   │  refresh the IP database if older than 7 days (DB-IP Lite city + ASN, AWS/Google cloud ranges, Tor list)
   │  look up each distinct IP: country, city, owner, cloud/Tor tags
   │  count the facts: users per IP, each user's IPs, country timeline with minutes, km and km/h
   │  choose users: IP outside Malaysia · cloud or Tor IP · IP many customers used briefly
   │                · many new IPs in one hour · random 1% of the rest
   │  write one card per chosen user (~380 tokens)
   │
 JOB 2  AI ANALYSIS (LLM, hours; stop and resume safe)
   │  riskiest first, 4 at a time: risk + evidence + why not the other + suggested check
   │  code checks every answer (fields, labels, every number in the card); one retry
   │  "unsure" gets a second look with thinking on
   │  writes a user report per user
   │
 JOB 3  REPORT (code, seconds)
      results.csv / results.parquet, high_risk_users.csv, daily report (HTML)
```

Risk labels: **high risk** (review first), **unsure** (review), **low risk** (no action needed).

## Folders

```
ip_watch/
  jobs/        job1_prepare.py  job2_analyse_users.py  job3_report.py
  app/         config, ip_lookup, facts, cards, llm_client, verdict, reports/
  tools/       make_mock_data.py (mock log with real IP ranges), evaluate.py (score against the mock truth)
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
3. Settings: copy the example and check the LLM lines match Lemonade (address, model name).
   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```
4. Check Lemonade answers and the model name is right:
   ```powershell
   curl.exe http://localhost:13305/v1/models
   ```
5. Run the tests (about 20 s; no LLM needed):
   ```powershell
   uv run pytest -q
   ```

### 2. Make the mock log (first time only, about 1 minute)

Downloads the IP database (about 95 MB, once a week) and writes `mock/activity_20261222_2000_to_20261223_1000.parquet`.
```powershell
uv run --group mock python tools/make_mock_data.py
```
A CSV of 2,000 users to read in Excel is in `mock/csv/`.

### 3. Run the three jobs

```powershell
uv run python -m jobs.job1_prepare --input mock/activity_20261222_2000_to_20261223_1000.parquet
uv run python -m jobs.job2_analyse_users --sample 100
uv run python -m jobs.job3_report
```
- Start job 2 with `--sample 100` (a fair random 100 users) to measure the speed and quality on The Box. The log
  line `Done ... users/s; about N min left` gives the speed. Then run it again without `--sample` for all users:
  users already done are skipped.
- While job 2 runs, another PowerShell window can run `uv run python -m jobs.job3_report --progress`.
- Score the result against the mock truth: `uv run python tools/evaluate.py`

### 4. Open the reports

```
output\window=20261222_2000\job3\daily_report.html        the daily report (links to every user report)
output\window=20261222_2000\job2\users\<user_id>.html     one page per chosen user
output\window=20261222_2000\job3\results.csv              one row per chosen user (Excel)
```

## Settings worth knowing (`.env`)

| Setting | Default | What it does |
|---|---|---|
| `LLM_CONCURRENCY` | 4 | Calls at a time. Measure 1, 2 and 4 on The Box: more is only faster if Lemonade serves calls in parallel |
| `LLM_THINKING_SWITCH` | fields | How thinking is turned on/off: `fields` for Lemonade (as in IDES), `tags` for LM Studio + Qwen 3 |
| `LLM_JSON_SCHEMA` | true | Constrained JSON output; set `false` if Lemonade rejects `response_format` |
| `JOB2_STOP_AT` | empty | `HH:MM`: no new user starts after this; run job 2 again later to finish |
| `IPW_RANDOM_CHECK_SHARE` | 0.01 | Random sample of users the rules did not choose (measures what the rules miss) |
| `IPW_HOSTING_OWNERS`, `IPW_HOME_MOBILE_OWNERS` | see `.env.example` | Owner-name lists for the "hosting or VPN company" tag and the roaming hint |

## Known limits

- **Malaysian residential proxies** look like home IPs; only the "shared briefly" rule and the random check can
  find them. The daily report shows the random-check result so this blind spot is visible.
- **VPN users and travellers** cause most false alarms. There is no history (each window is judged alone).
- The free IP database has country and owner, not "mobile / VPN / data centre"; the owner-name lists and the
  published cloud ranges fill part of that gap.

IP data: [DB-IP](https://db-ip.com) Lite (CC BY 4.0), AWS and Google Cloud published ranges, Tor Project exit list.
