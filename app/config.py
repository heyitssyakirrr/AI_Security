"""Settings, read from `.env` in the project folder (and the environment, which wins)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value[:1] in {'"', "'"} and value[1:].find(value[0]) >= 0:  # quoted: keep everything inside the quotes
            value = value[1 : 1 + value[1:].find(value[0])]
        else:  # unquoted: a ' #' starts a comment
            value = re.split(r"(?:^|\s)#", value, maxsplit=1)[0].strip()
        values[key.strip()] = value
    return values


@dataclass(frozen=True)
class Settings:
    input_file: Path
    time_column: str
    user_column: str
    ip_column: str
    output_root: Path
    reference_dir: Path
    home_country: str
    ip_db_max_age_days: int
    ip_db_url_template: str
    cloud_range_urls: tuple[str, ...]
    tor_list_url: str
    download_timeout_seconds: int
    brief_touch_rows: int  # an account is "brief" on an IP with this many events or fewer there
    shared_ip_min_users: int  # an IP is "used briefly by many accounts" with at least this many brief accounts ...
    shared_ip_min_brief_share: float  # ... that are at least this share of the IP's accounts
    card_max_ips: int
    card_max_stretches: int
    llm_base_url: str
    llm_chat_path: str
    llm_model: str
    llm_api_key: str
    llm_concurrency: int
    llm_timeout_seconds: int
    llm_max_tokens: int
    llm_json_schema: bool
    llm_thinking_switch: str  # how thinking is turned off: "fields" (Lemonade / llama.cpp), "tags" (LM Studio), "none"
    llm_use_proxy: bool
    job2_stop_at: str  # HH:MM, empty = no cutoff
    user_limit: int  # 0 = all chosen users (a small number for a quick test)

    @property
    def chat_url(self) -> str:
        return self.llm_base_url.rstrip("/") + "/" + self.llm_chat_path.lstrip("/")


def _bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(env_file: Path | None = None) -> Settings:
    raw = _read_env_file(env_file or PROJECT / ".env")
    raw.update({k: v for k, v in os.environ.items() if k.startswith(("IPW_", "LLM_", "JOB2_"))})

    def get(key: str, default: str) -> str:
        return raw.get(key, default)

    def path(key: str, default: str) -> Path:
        value = Path(get(key, default))
        return value if value.is_absolute() else PROJECT / value

    return Settings(
        input_file=path("IPW_INPUT_FILE", "input/activity.parquet"),
        time_column=get("IPW_TIME_COLUMN", "event_time"),
        user_column=get("IPW_USER_COLUMN", "user_id"),
        ip_column=get("IPW_IP_COLUMN", "ip_address"),
        output_root=path("IPW_OUTPUT_ROOT", "output"),
        reference_dir=path("IPW_REFERENCE_DIR", "reference"),
        home_country=get("IPW_HOME_COUNTRY", "MY"),
        ip_db_max_age_days=int(get("IPW_IP_DB_MAX_AGE_DAYS", "7")),
        ip_db_url_template=get(
            "IPW_IP_DB_URL_TEMPLATE",
            "https://download.db-ip.com/free/dbip-{kind}-lite-{month}.csv.gz",
        ),
        cloud_range_urls=tuple(
            u.strip()
            for u in get(
                "IPW_CLOUD_RANGE_URLS",
                "https://ip-ranges.amazonaws.com/ip-ranges.json,https://www.gstatic.com/ipranges/cloud.json",
            ).split(",")
            if u.strip()
        ),
        tor_list_url=get("IPW_TOR_LIST_URL", "https://check.torproject.org/torbulkexitlist"),
        download_timeout_seconds=int(get("IPW_DOWNLOAD_TIMEOUT_SECONDS", "120")),
        brief_touch_rows=int(get("IPW_BRIEF_TOUCH_ROWS", "3")),
        shared_ip_min_users=int(get("IPW_SHARED_IP_MIN_USERS", "5")),
        shared_ip_min_brief_share=float(get("IPW_SHARED_IP_MIN_BRIEF_SHARE", "0.8")),
        card_max_ips=int(get("IPW_CARD_MAX_IPS", "15")),
        card_max_stretches=int(get("IPW_CARD_MAX_STRETCHES", "12")),
        llm_base_url=get("LLM_BASE_URL", "http://localhost:13305"),
        llm_chat_path=get("LLM_CHAT_PATH", "/v1/chat/completions"),
        llm_model=get("LLM_MODEL", "Qwen3.5-4B-GGUF"),
        llm_api_key=get("LLM_API_KEY", ""),
        llm_concurrency=int(get("LLM_CONCURRENCY", "4")),
        llm_timeout_seconds=int(get("LLM_TIMEOUT_SECONDS", "300")),
        llm_max_tokens=int(get("LLM_MAX_TOKENS", "500")),
        llm_json_schema=_bool(get("LLM_JSON_SCHEMA", "true")),
        llm_thinking_switch=get("LLM_THINKING_SWITCH", "fields"),
        llm_use_proxy=_bool(get("LLM_USE_PROXY_SETTINGS", "false")),
        job2_stop_at=get("JOB2_STOP_AT", ""),
        user_limit=int(get("IPW_USER_LIMIT", "0")),
    )
