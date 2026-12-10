# -*- coding: utf-8 -*-
"""Periksa .env tanpa mencetak nilai rahasia.

Jalankan: .\.venv\Scripts\python.exe check_env.py
"""

from __future__ import annotations

import sys

import requests

from auto_presensi.config import load_settings, ConfigError

PLACEHOLDER_USERS = {"***", "you@student.pens.ac.id"}
PLACEHOLDER_PASSWORD = "ganti_password_aman"


def _is_placeholder_token(token: str) -> bool:
    if ":" not in token:
        return False
    secret = token.split(":", 1)[1]
    return bool(secret) and set(secret) == {"A"}


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Belum lengkap/valid: {exc}")
        return 1

    print(f"PENS_USERNAME: terisi (len={len(settings.pens_username)})")
    if settings.pens_username.strip() in PLACEHOLDER_USERS:
        print("  -> masih nilai contoh")
    print(f"PENS_PASSWORD: terisi (len={len(settings.pens_password)})")
    if settings.pens_password == PLACEHOLDER_PASSWORD:
        print("  -> masih nilai contoh")
    print(f"TELEGRAM_TOKEN: terisi (len={len(settings.telegram_token)})")
    if _is_placeholder_token(settings.telegram_token):
        print("  -> masih token contoh")
    print(f"TELEGRAM_CHAT_ID: {settings.telegram_chat_id}")

    try:
        response = requests.get(
            f"https://api.telegram.org/bot{settings.telegram_token}/getMe",
            timeout=15,
        )
        data = response.json()
    except Exception as exc:
        print(f"Telegram tidak bisa dicek: {type(exc).__name__}")
        return 1

    if response.status_code == 200 and data.get("ok"):
        bot = data.get("result", {})
        print(f"Telegram OK: @{bot.get('username')} (id {bot.get('id')})")
        return 0

    description = data.get("description", "unknown error")
    print(f"Telegram gagal: HTTP {response.status_code} - {description}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())