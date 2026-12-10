# -*- coding: utf-8 -*-
"""Orkestrator: siklus pemantauan dan poller Telegram."""

from __future__ import annotations

import html
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from auto_presensi.config import Settings
from auto_presensi.ethol import AuthError, EtholClient, SubmitResult, TransientError
from auto_presensi.logic import Course, format_wib, now_wib, should_run_now
from auto_presensi.store import StateStore, write_json_atomic
from auto_presensi.telegram import TelegramBot, TelegramError

LOG = logging.getLogger("presensi")

HELP_TEXT = (
    "⚙️ <b>Bantuan</b>\n\n"
    "/mode — ganti mode otomatis/manual\n"
    "/status — cek status bot\n"
    "/start — menu utama\n\n"
    "Bot hanya mengirim presensi saat jendela jadwal aktif."
)


def load_mode(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        mode = str(data.get("mode", "auto")).lower()
    except (OSError, json.JSONDecodeError, AttributeError):
        mode = "auto"
    return mode if mode in {"auto", "manual"} else "auto"


def save_mode(path: Path, mode: str) -> None:
    write_json_atomic(path, {"mode": mode})


class App:
    def __init__(
        self,
        settings: Settings,
        courses: list[Course],
        store: StateStore,
        *,
        dry_run: bool = False,
    ):
        self.settings = settings
        self.courses = courses
        self.store = store
        self.dry_run = dry_run
        self.stop_event = threading.Event()
        self._submit_lock = threading.Lock()
        self._alert_lock = threading.Lock()
        self._last_alert_at = 0.0
        self.health: dict[str, Any] = {
            "started_at": time.time(),
            "last_cycle_at": None,
            "last_success_at": None,
            "last_error": None,
            "auth_failures": 0,
            "active_sessions": 0,
            "mode": load_mode(settings.mode_file),
        }

        self.ethol = EtholClient(
            settings.base_url,
            settings.pens_username,
            settings.pens_password,
            log=lambda message: LOG.info("%s", message),
        )
        self.telegram = TelegramBot(
            settings.telegram_token,
            settings.telegram_chat_id,
            log=lambda message: LOG.warning("%s", message),
        )

    # --- loop utama ---------------------------------------------------------

    def run_forever(self) -> None:
        monitor = threading.Thread(
            target=self._monitor_loop, name="monitor", daemon=True
        )
        monitor.start()
        try:
            self._poller_loop()
        finally:
            self.stop_event.set()
            monitor.join(timeout=10)
            self._write_health()

    def _monitor_loop(self) -> None:
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                self._cycle()
            except Exception:
                LOG.exception("error tak terduga pada siklus pemantauan")
            finally:
                self.health["last_cycle_at"] = time.time()
                self._write_health()
            elapsed = time.monotonic() - started
            self.stop_event.wait(max(1.0, self.settings.poll_interval - elapsed))

    def _write_health(self) -> None:
        payload = {
            "version": 1,
            "updated_at": time.time(),
            "dry_run": self.dry_run,
            **self.health,
        }
        try:
            write_json_atomic(self.settings.status_file, payload)
        except OSError as exc:
            LOG.warning("tidak bisa menulis status: %s", exc)

    def _cycle(self) -> None:
        now_dt = now_wib()
        now_ts = time.time()
        if not should_run_now(
            now_dt,
            self.settings.window_start,
            self.settings.window_end,
            self.settings.weekdays_only,
        ):
            self.health["active_sessions"] = 0
            return

        self.store.prune(now_ts)
        mode = load_mode(self.settings.mode_file)
        self.health["mode"] = mode
        active_count = 0

        for course in self.courses:
            if self.stop_event.is_set():
                return
            try:
                aktif = self.ethol.fetch_active(course)
            except AuthError as exc:
                self._record_auth_failure(exc)
                return
            except TransientError as exc:
                self.health["last_error"] = str(exc)
                LOG.warning("gagal cek sesi %s: %s", course.title, exc)
                continue

            if not aktif:
                continue
            active_count += 1

            session_key = str(aktif.get("key") or "")
            if not session_key:
                self.health["last_error"] = "respons sesi tanpa 'key'"
                continue

            key = f"{course.id}:{session_key}"
            self._handle_candidate(course, key, mode, now_ts)

        self.health["active_sessions"] = active_count
        self.store.save()

    # --- penanganan sesi ----------------------------------------------------

    def _handle_candidate(
        self,
        course: Course,
        key: str,
        mode: str,
        now_ts: float,
        *,
        allow_prompted: bool = False,
        edit_target: int | None = None,
    ) -> None:
        with self._submit_lock:
            if self.dry_run:
                if mode == "auto":
                    LOG.info(
                        "[dry-run] akan mengirim presensi otomatis: %s",
                        course.title,
                    )
                else:
                    LOG.info(
                        "[dry-run] akan mengirim permintaan konfirmasi: %s",
                        course.title,
                    )
                return

            claimed = self.store.claim(
                key,
                now=now_ts,
                max_attempts=self.settings.max_attempts,
                retry_delay=self.settings.retry_delay,
                manual_mode=(mode == "manual"),
                allow_prompted=allow_prompted,
            )
            if not claimed:
                return

            if mode == "auto":
                self._submit_and_report(course, key, mode, edit_target=edit_target)
                return

            text, keyboard = self._prompt_message(course)
            message = self.telegram.send(text, keyboard)
            if message is None:
                self.store.release(key)
                self.store.save()
                return
            self.store.mark_prompted(key, now_ts)
            self.store.save()

    def _submit_and_report(
        self,
        course: Course,
        key: str,
        mode: str,
        *,
        edit_target: int | None = None,
    ) -> None:
        try:
            result = self.ethol.submit(course)
        except AuthError as exc:
            self.store.mark_failed(key)
            self.store.save()
            self._record_auth_failure(exc)
            if edit_target is not None:
                self._edit_or_send(
                    edit_target,
                    f"🔴 Sesi ETHOL tidak valid.\n{html.escape(str(exc)[:300])}",
                )
            return
        except TransientError as exc:
            self.store.release(key)
            self.store.save()
            self.health["last_error"] = str(exc)
            LOG.warning("gagal kirim presensi %s: %s", course.title, exc)
            if edit_target is not None:
                self._edit_or_send(
                    edit_target,
                    f"⚠️ Gagal kirim: {html.escape(str(exc)[:300])}\n\n"
                    "Siklus berikutnya akan mencoba lagi.",
                )
            else:
                self._maybe_alert(
                    "⚠️ Gagal mengirim presensi "
                    f"{html.escape(course.title)}: {html.escape(str(exc)[:300])}",
                    cooldown=600,
                )
            return

        if result.status in ("ok", "already"):
            self.store.mark_done(key)
            self.store.save()
            self.health["last_success_at"] = time.time()
            self.health["last_error"] = None
            LOG.info("presensi %s selesai (%s): %s", course.title, mode, result.message)
            text = self._result_text(course, result, mode)
            if edit_target is not None:
                self._edit_or_send(edit_target, text)
            elif not self.dry_run:
                self.telegram.send(text)
            return

        self.store.mark_failed(key)
        self.store.save()
        entry = self.store.get_entry(key)
        attempts = entry.attempts if entry else 0
        self.health["last_error"] = result.message or result.status

        if result.status == "error" and attempts < self.settings.max_attempts:
            LOG.warning(
                "presensi %s gagal sementara (percobaan %d): %s",
                course.title,
                attempts,
                result.message,
            )
            if edit_target is not None:
                self._edit_or_send(
                    edit_target,
                    f"⚠️ Gagal sementara: {html.escape((result.message or '-')[:300])}\n\n"
                    "Siklus berikutnya akan mencoba lagi.",
                )
            return

        if attempts >= self.settings.max_attempts:
            self.store.mark_gave_up(key)
            self.store.save()
            LOG.error(
                "presensi %s gagal setelah %d percobaan: %s",
                course.title,
                attempts,
                result.message,
            )
            text = (
                "⚠️ <b>PRESENSI GAGAL</b>\n\n"
                f"Mata kuliah: <b>{html.escape(course.title)}</b>\n"
                f"Percobaan: {attempts}\n"
                f"Respons: {html.escape((result.message or '-')[:500])}\n\n"
                f"Buka manual: {html.escape(course.url)}"
            )
            if edit_target is not None:
                self._edit_or_send(edit_target, text)
            elif not self.dry_run:
                self.telegram.send(text)
            return

        LOG.warning(
            "presensi %s ditolak (percobaan %d/%d): %s",
            course.title,
            attempts,
            self.settings.max_attempts,
            result.message,
        )
        text = (
            f"⚠️ <b>Presensi ditolak</b> — {html.escape(course.title)}\n"
            f"({attempts}/{self.settings.max_attempts})\n"
            f"{html.escape((result.message or '-')[:300])}"
        )
        if edit_target is not None:
            self._edit_or_send(edit_target, text)
        elif not self.dry_run:
            self.telegram.send(text)

    def _result_text(self, course: Course, result: SubmitResult, mode: str) -> str:
        if result.status in ("ok", "already"):
            return (
                "🎉 <b>PRESENSI SUKSES</b>\n\n"
                f"Mata kuliah: <b>{html.escape(course.title)}</b>\n"
                f"Waktu: {format_wib(now_wib())}\n"
                f"Mode: {mode}"
            )
        if result.status == "rejected":
            return (
                "⚠️ <b>Presensi ditolak</b>\n\n"
                f"Mata kuliah: <b>{html.escape(course.title)}</b>\n"
                f"{html.escape((result.message or '-')[:500])}"
            )
        return (
            "⚠️ <b>Presensi gagal</b>\n\n"
            f"Mata kuliah: <b>{html.escape(course.title)}</b>\n"
            f"{html.escape((result.message or 'Kesalahan tidak dikenal')[:500])}"
        )

    def _prompt_message(self, course: Course) -> tuple[str, dict]:
        text = (
            "🔔 <b>PRESENSI TERBUKA</b>\n\n"
            f"Mata kuliah: <b>{html.escape(course.title)}</b>\n"
            "Dosen telah membuka presensi.\n\n"
            "Lakukan presensi sekarang atau lewati?"
        )
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": "✅ Lakukan Presensi",
                        "callback_data": f"absen_{course.id}",
                    },
                    {"text": "❌ Lewati", "callback_data": f"ignore_{course.id}"},
                ]
            ]
        }
        return text, keyboard

    def _record_auth_failure(self, exc: Exception) -> None:
        self.health["auth_failures"] += 1
        self.health["last_error"] = str(exc)
        LOG.error("autentikasi ETHOL gagal: %s", exc)
        self._maybe_alert(
            "🔴 <b>Gagal autentikasi ETHOL</b>\n"
            f"{html.escape(str(exc)[:500])}\n\n"
            "Cek kredensial. Siklus berikutnya mencoba lagi.",
            cooldown=1800,
        )

    def _maybe_alert(self, text: str, cooldown: int = 1800) -> None:
        if self.dry_run:
            LOG.info("[dry-run] alert: %s", text[:200])
            return
        now_ts = time.time()
        with self._alert_lock:
            if now_ts - self._last_alert_at < cooldown:
                return
            self._last_alert_at = now_ts
        if self.telegram.send(text) is not None:
            LOG.info("alert terkirim")

    # --- Telegram -----------------------------------------------------------

    def _poller_loop(self) -> None:
        offset = self.store.offset
        LOG.info("poller Telegram aktif (offset %d)", offset)
        while not self.stop_event.is_set():
            try:
                updates = self.telegram.get_updates(offset=offset, timeout=25)
            except TelegramError as exc:
                LOG.warning("poller Telegram berganti jeda: %s", exc)
                self.stop_event.wait(5)
                continue

            for update in updates:
                if self.stop_event.is_set():
                    break
                try:
                    self._handle_update(update)
                except Exception:
                    LOG.exception("gagal memproses update %s", update.get("update_id"))
                offset = int(update.get("update_id", offset)) + 1
                self.store.offset = offset
                self.store.save()

    def _handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            self._handle_callback(update["callback_query"])
            return

        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        chat_id = str((message.get("chat") or {}).get("id", ""))
        if chat_id != self.settings.telegram_chat_id:
            return

        if text in ("/start", "/help"):
            self.telegram.send(
                HELP_TEXT,
                reply_markup={
                    "inline_keyboard": [
                        [
                            {"text": "⚙️ Pilih Mode", "callback_data": "show_mode"},
                            {"text": "📊 Status", "callback_data": "check_status"},
                        ]
                    ]
                },
            )
        elif text in ("/mode", "mode", "menu"):
            self.telegram.send(
                self._mode_text(load_mode(self.settings.mode_file)),
                reply_markup=self._mode_keyboard(),
            )
        elif text in ("/status", "status", "/cek"):
            self.telegram.send(self._status_text())
        else:
            self.telegram.send("Perintah tidak dikenali. Pakai /help.")

    def _handle_callback(self, query: dict) -> None:
        callback_id = str(query.get("id", ""))
        message = query.get("message") or {}
        chat_id = str((message.get("chat") or {}).get("id", ""))
        if chat_id != self.settings.telegram_chat_id:
            self.telegram.answer_callback(callback_id, "Ini bukan chat ini.")
            return

        data = str(query.get("data") or "")
        message_id = message.get("message_id")

        if data == "set_mode_auto":
            self._set_mode("auto")
            self.telegram.answer_callback(callback_id, "Mode: OTOMATIS")
            self._edit_or_send(
                message_id, self._mode_text("auto"), self._mode_keyboard()
            )
            return

        if data == "set_mode_manual":
            self._set_mode("manual")
            self.telegram.answer_callback(callback_id, "Mode: MANUAL")
            self._edit_or_send(
                message_id, self._mode_text("manual"), self._mode_keyboard()
            )
            return

        if data == "check_status":
            self.telegram.answer_callback(callback_id, "Diproses.")
            self._edit_or_send(message_id, self._status_text())
            return

        if data == "show_mode":
            self.telegram.answer_callback(callback_id, "Mode saat ini")
            self._edit_or_send(
                message_id,
                self._mode_text(load_mode(self.settings.mode_file)),
                self._mode_keyboard(),
            )
            return

        prefix, action = ("absen_", "submit") if data.startswith("absen_") else (
            ("ignore_", "ignore") if data.startswith("ignore_") else ("", "")
        )
        if not action:
            self.telegram.answer_callback(callback_id, "Perintah tidak dikenali.")
            return

        try:
            course_id = int(data[len(prefix):])
        except ValueError:
            self.telegram.answer_callback(callback_id, "Data tidak valid.")
            return

        course = next((item for item in self.courses if item.id == course_id), None)
        if course is None:
            self.telegram.answer_callback(callback_id, "Mata kuliah tidak dikenal.")
            return

        self.telegram.answer_callback(callback_id, "Memproses...")
        try:
            aktif = self.ethol.fetch_active(course)
        except AuthError as exc:
            self._record_auth_failure(exc)
            self._edit_or_send(
                message_id,
                f"🔴 Sesi ETHOL tidak valid.\n{html.escape(str(exc)[:300])}",
            )
            return
        except TransientError as exc:
            self._edit_or_send(
                message_id,
                f"⚠️ Gagal cek sesi: {html.escape(str(exc)[:300])}",
            )
            return

        if not aktif:
            self._edit_or_send(
                message_id,
                f"ℹ️ Sesi untuk {html.escape(course.title)} tidak aktif lagi.",
            )
            return

        session_key = str(aktif.get("key") or "")
        if not session_key:
            self._edit_or_send(message_id, "Respons sesi tidak lengkap (tanpa 'key').")
            return

        key = f"{course.id}:{session_key}"
        with self._submit_lock:
            claimed = self.store.claim(
                key,
                now=time.time(),
                max_attempts=self.settings.max_attempts,
                retry_delay=self.settings.retry_delay,
                manual_mode=True,
                allow_prompted=True,
            )
            if not claimed:
                self._edit_or_send(
                    message_id,
                    "ℹ️ Sesi ini sudah diproses atau maksimum percobaan tercapai.",
                )
                return
            if action == "submit":
                self._submit_and_report(
                    course, key, "manual", edit_target=message_id
                )
            else:
                self.store.mark_ignored(key)
                self.store.save()
                self._edit_or_send(
                    message_id,
                    f"ℹ️ Presensi untuk {html.escape(course.title)} dilewati.",
                )

    # --- teks ---------------------------------------------------------------

    def _edit_or_send(self, message_id: int | None, text: str) -> None:
        if message_id is None:
            if not self.dry_run:
                self.telegram.send(text)
            return
        if self.dry_run:
            LOG.info("[dry-run] edit pesan %s: %s", message_id, text[:120])
            return
        self.telegram.edit(message_id, text)

    def _set_mode(self, mode: str) -> None:
        save_mode(self.settings.mode_file, mode)
        self.health["mode"] = mode
        LOG.info("mode diubah ke %s", mode)

    def _mode_text(self, mode: str) -> str:
        return (
            "⚙️ <b>PENGATURAN MODE PRESENSI</b>\n\n"
            f"Status saat ini: <b>{'🤖 OTOMATIS' if mode == 'auto' else '✋ MANUAL'}</b>\n\n"
            "• <b>Otomatis</b>: begitu presensi terbuka, sistem langsung absen.\n"
            "• <b>Manual</b>: sistem mengirim tombol konfirmasi.\n\n"
            "Pilih mode di bawah ini:"
        )

    def _mode_keyboard(self) -> dict:
        current = load_mode(self.settings.mode_file)
        return {
            "inline_keyboard": [
                [
                    {
                        "text": "🤖 Mode Otomatis"
                        + (" (Aktif)" if current == "auto" else ""),
                        "callback_data": "set_mode_auto",
                    },
                    {
                        "text": "✋ Mode Manual"
                        + (" (Aktif)" if current == "manual" else ""),
                        "callback_data": "set_mode_manual",
                    },
                ],
                [{"text": "📊 Cek Status", "callback_data": "check_status"}],
            ]
        }

    def _status_text(self) -> str:
        mode = load_mode(self.settings.mode_file)
        last_cycle = self.health["last_cycle_at"]
        last_success = self.health["last_success_at"]
        error = self.health["last_error"]
        lines = [
            "📊 <b>STATUS PRESENSI PENS</b>",
            "",
            f"• Mode: <b>{'🤖 OTOMATIS' if mode == 'auto' else '✋ MANUAL'}</b>",
            f"• Jendela: {self.settings.window_start}–{self.settings.window_end} WIB"
            + (" (Senin–Jumat)" if self.settings.weekdays_only else " (setiap hari)"),
            f"• Pengecekan: tiap {self.settings.poll_interval} detik",
            f"• Sesi terbuka (siklus terakhir): {self.health['active_sessions']}",
            f"• Terakhir diperiksa: {format_wib(datetime.fromtimestamp(last_cycle) if last_cycle else None)}",
            f"• Pencapaian terakhir: {format_wib(datetime.fromtimestamp(last_success) if last_success else None)}",
            f"• Autentikasi gagal: {self.health['auth_failures']}",
            "• Error terakhir: "
            + (html.escape(str(error))[:300] if error else "—"),
        ]
        if self.dry_run:
            lines.append("• DRY-RUN: tidak ada aksi nyata")
        return "\n".join(lines)
