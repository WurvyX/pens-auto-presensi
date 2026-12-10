# -*- coding: utf-8 -*-
"""Konfigurasi aplikasi presensi.

Kredensial wajib berasal dari lingkungan (variabel env atau file .env lokal).
Tidak ada nilai default yang sensitif: bila belum diisi, aplikasi berhenti
dengan pesan yang jelas alih-alih memakai kredensial dari kode.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULT_BASE_URL = "https://ethol.pens.ac.id"
CAS_LOGIN_URL = (
    "https://login.pens.ac.id/cas/login?service="
    "https%3A%2F%2Fethol.pens.ac.id%2Fapi%2Fauth%2Fcas-callback"
)

_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]{20,}$")


class ConfigError(RuntimeError):
    """Konfigurasi tidak lengkap atau tidak valid."""


def _load_dotenv(path: Path, env: dict[str, str]) -> None:
    """Isi nilai kosong dari .env. Variabel lingkungan yang sudah ada menang."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in env:
            env[key] = value


def _required(env: Mapping[str, str], name: str) -> str:
    value = (env.get(name) or "").strip()
    if not value:
        raise ConfigError(f"Variabel {name} belum diisi (isi .env atau secret GitHub).")
    return value


def _optional(env: Mapping[str, str], name: str, default: str) -> str:
    return (env.get(name) or "").strip() or default


def _hms(value: str, name: str) -> str:
    parts = value.split(":")
    if len(parts) == 2:
        parts.append("0")
    if len(parts) != 3:
        raise ConfigError(f"{name} harus format HH:MM atau HH:MM:SS, dapat '{value}'.")
    try:
        hour, minute, second = (int(part) for part in parts)
    except ValueError as exc:
        raise ConfigError(f"{name} harus angka, dapat '{value}'.") from exc
    if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60):
        raise ConfigError(f"{name} di luar rentang wajar, dapat '{value}'.")
    return f"{hour:02d}:{minute:02d}:{second:02d}"


def _int(env: Mapping[str, str], name: str, default: int, minimum: int) -> int:
    raw = _optional(env, name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} harus bilangan bulat, dapat '{raw}'.") from exc
    if value < minimum:
        raise ConfigError(f"{name} minimal {minimum}, dapat '{raw}'.")
    return value


def _path(env: Mapping[str, str], name: str, default: str, base: Path) -> Path:
    path = Path(_optional(env, name, default)).expanduser()
    return path if path.is_absolute() else (base / path)


@dataclass(frozen=True)
class Settings:
    pens_username: str
    pens_password: str
    telegram_token: str
    telegram_chat_id: str
    base_url: str
    courses_file: Path
    data_dir: Path
    mode_file: Path
    window_start: str
    window_end: str
    weekdays_only: bool
    poll_interval: int
    max_attempts: int
    retry_delay: int
    retention_days: int

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def status_file(self) -> Path:
        return self.data_dir / "status.json"

    @property
    def log_file(self) -> Path:
        return self.data_dir / "presensi.log"


def load_settings(
    base_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    base = Path(base_dir or BASE_DIR).resolve()
    env = dict(os.environ if environ is None else environ)
    _load_dotenv(base / ".env", env)

    token = _required(env, "TELEGRAM_TOKEN")
    if not _TOKEN_RE.match(token):
        raise ConfigError("TELEGRAM_TOKEN tidak valid (format <id>:<token>).")

    chat_id = _required(env, "TELEGRAM_CHAT_ID")
    if not chat_id.lstrip("-").isdigit():
        raise ConfigError("TELEGRAM_CHAT_ID harus berupa angka.")

    window_start = _hms(_optional(env, "PENS_WINDOW_START", "07:45:00"), "PENS_WINDOW_START")
    window_end = _hms(_optional(env, "PENS_WINDOW_END", "17:15:00"), "PENS_WINDOW_END")

    return Settings(
        pens_username=_required(env, "PENS_USERNAME"),
        pens_password=_required(env, "PENS_PASSWORD"),
        telegram_token=token,
        telegram_chat_id=chat_id,
        base_url=_optional(env, "ETHOL_BASE_URL", DEFAULT_BASE_URL).rstrip("/"),
        courses_file=_path(env, "PENS_COURSES_FILE", "courses.json", base),
        data_dir=_path(env, "PENS_DATA_DIR", "data", base),
        mode_file=base / "mode.json",
        window_start=window_start,
        window_end=window_end,
        weekdays_only=_optional(env, "PENS_WEEKDAYS_ONLY", "1").lower()
        not in {"0", "false", "no"},
        poll_interval=_int(env, "PENS_POLL_INTERVAL", 30, minimum=5),
        max_attempts=_int(env, "PENS_MAX_ATTEMPTS", 3, minimum=1),
        retry_delay=_int(env, "PENS_RETRY_DELAY", 90, minimum=0),
        retention_days=_int(env, "PENS_RETENTION_DAYS", 7, minimum=1),
    )