# -*- coding: utf-8 -*-
"""Kecil-kecilan helpers untuk bot Telegram."""

from __future__ import annotations

import time
from typing import Any

import requests


class TelegramError(RuntimeError):
    pass


class TelegramBot:
    def __init__(
        self,
        token: str,
        chat_id: str,
        *,
        timeout: int = 35,
        log: Any = None,
    ):
        self._api = f"https://api.telegram.org/bot{token}"
        self._chat_id = str(chat_id)
        self._timeout = timeout
        self._log = log or (lambda _message: None)

    def _call(
        self,
        method: str,
        payload: dict[str, Any],
        *,
        attempts: int = 3,
    ) -> Any:
        url = f"{self._api}/{method}"
        last_error = "unknown"
        for attempt in range(1, attempts + 1):
            try:
                response = requests.post(url, json=payload, timeout=self._timeout)
            except requests.RequestException as exc:
                last_error = f"koneksi: {exc}"
            else:
                if response.status_code == 200:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        raise TelegramError("respons Telegram bukan JSON") from exc
                    if data.get("ok") is not True:
                        raise TelegramError(
                            f"Telegram menolak: {data.get('description')}"
                        )
                    return data.get("result")
                if response.status_code == 429:
                    try:
                        retry_after = int(
                            response.json().get("parameters", {}).get("retry_after", 2)
                        )
                    except (ValueError, AttributeError):
                        retry_after = 2
                    last_error = "rate limit"
                    if attempt < attempts:
                        time.sleep(min(retry_after, 30))
                        continue
                elif response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}"
                else:
                    raise TelegramError(
                        f"HTTP {response.status_code}: {response.text[:200]}"
                    )
            if attempt < attempts:
                time.sleep(2 * attempt)
        raise TelegramError(f"gagal memanggil {method}: {last_error}")

    def send(
        self,
        text: str,
        reply_markup: dict | None = None,
    ) -> dict | None:
        payload: dict[str, Any] = {
            "chat_id": self._chat_id,
            "text": text,
            "parse_mode": "HTML",
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            return self._call("sendMessage", payload)
        except TelegramError as exc:
            self._log(f"gagal kirim pesan Telegram: {exc}")
            return None

    def edit(
        self,
        message_id: int,
        text: str,
        reply_markup: dict | None = None,
    ) -> dict | None:
        payload: dict[str, Any] = {
            "chat_id": self._chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            return self._call("editMessageText", payload)
        except TelegramError as exc:
            self._log(f"gagal mengedit pesan Telegram: {exc}")
            return None

    def answer_callback(self, callback_query_id: str, text: str | None = None) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
        try:
            self._call("answerCallbackQuery", payload, attempts=2)
        except TelegramError as exc:
            self._log(f"gagal menjawab callback: {exc}")

    def get_updates(self, offset: int, timeout: int = 25) -> list[dict]:
        try:
            result = self._call(
                "getUpdates",
                {"offset": offset, "timeout": timeout, "drop_pending_updates": False},
                attempts=1,
            )
        except TelegramError:
            raise
        return result or []