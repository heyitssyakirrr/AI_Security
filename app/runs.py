"""Shared job plumbing: the window folder, logging with START/END lines, small file helpers."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
import time
from datetime import datetime
from pathlib import Path

LATEST = "latest_window.txt"
_SAFE = re.compile(r"[A-Za-z0-9._-]{1,100}")


def user_file(user_id: str) -> str:
    """A file name for a user: the ID itself when it is safe, else a short hash of it."""
    if _SAFE.fullmatch(user_id) and user_id not in {".", ".."}:
        return user_id
    return "u_" + hashlib.sha1(user_id.encode("utf-8")).hexdigest()[:16]


def card_sha(card: str) -> str:
    """Fingerprint of a card: a verdict is reused only for the card it was given."""
    return hashlib.sha256(card.encode("utf-8")).hexdigest()[:16]


def verdict_for(
    users_dir: Path,
    user_id: str,
    card: str,
    *,
    prompt_version: str | None = None,
    model: str | None = None,
    retry_failed: bool = False,
) -> dict | None:
    """The saved verdict of a user, only if it was made for this exact card (job 1 may have been re-run) and, when
    given, with that prompt version and model (a changed prompt or model means every account is asked again).

    With retry_failed, a verdict the AI never produced (status ai_failed) counts as missing, so job 2
    asks again on a re-run. Reports leave it off and still show those users as "not assessed".
    """
    path = users_dir / f"{user_file(user_id)}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("card_sha") != card_sha(card):
        return None
    if prompt_version is not None and data.get("prompt_version") != prompt_version:
        return None
    if model is not None and data.get("model") != model:
        return None
    if retry_failed and data.get("status") == "ai_failed":
        return None
    return data


def sql_path(path: Path) -> str:
    """A file path as a quoted SQL string: safe for folder names with an apostrophe."""
    return "'" + path.as_posix().replace("'", "''") + "'"


def parquet_sql(path: Path) -> str:
    return f"read_parquet({sql_path(path)})"


def window_name(start: datetime) -> str:
    return f"window={start:%Y%m%d_%H%M}"


def window_dir(output_root: Path, name: str | None = None) -> Path:
    """The folder of a window; without a name, the last window job 1 prepared."""
    if name is None:
        latest = output_root / LATEST
        if not latest.exists():
            raise SystemExit(f"No window found: run job 1 first ({latest} is missing)")
        name = latest.read_text(encoding="utf-8").strip()
    if not name.startswith("window="):
        name = f"window={name}"
    return output_root / name


def start_logging(job: str, folder: Path) -> logging.Logger:
    """Log to the console and to <window>/logs/<job>_<time>.log. Logs never contain user IDs."""
    (folder / "logs").mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    for handler in (
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(folder / "logs" / f"{job}_{stamp}.log", encoding="utf-8"),
    ):
        handler.setFormatter(fmt)
        root.addHandler(handler)
    return logging.getLogger(job)


class JobRun:
    """`with JobRun(log, "job1"):` writes START and END: OK | FAILED | STOPPED, and exits 1 on failure."""

    def __init__(self, log: logging.Logger, job: str) -> None:
        self.log, self.job, self.status = log, job, "OK"

    def __enter__(self) -> JobRun:
        self.started = time.monotonic()
        self.log.info("START %s", self.job)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        took = time.monotonic() - self.started
        if exc_type is not None and not issubclass(exc_type, SystemExit):
            self.log.exception("END: FAILED %s after %.1f s", self.job, took)
            sys.exit(1)
        if exc_type is SystemExit and exc is not None and exc.code not in (0, None):
            self.log.error("END: FAILED %s after %.1f s: %s", self.job, took, exc.code)
            return False
        self.log.info("END: %s %s after %.1f s", self.status, self.job, took)
        return False


def write_json(path: Path, data: object) -> None:
    """Write via a temporary file, so a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(path)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
