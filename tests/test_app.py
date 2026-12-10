# -*- coding: utf-8 -*-

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from auto_presensi.config import load_settings
from auto_presensi.ethol import AuthError, SubmitResult
from auto_presensi.logic import parse_courses
from auto_presensi.app import App
from auto_presensi.store import DONE, StateStore


class FakeEthol:
    def __init__(self, active):
        self.active = active
        self.submissions = []
        self.auth_error = None

    def fetch_active(self, course):
        if self.auth_error is not None:
            raise self.auth_error
        return self.active.get(course.id)

    def submit(self, course):
        self.submissions.append(course.id)
        return SubmitResult("ok", "berhasil")


class FakeTelegram:
    def __init__(self):
        self.messages = []
        self.edits = []
        self.answers = []

    def send(self, text, reply_markup=None):
        self.messages.append({"text": text, "markup": reply_markup})
        return {"message_id": len(self.messages)}

    def edit(self, message_id, text, reply_markup=None):
        self.edits.append({"message_id": message_id, "text": text})
        return {}

    def answer_callback(self, callback_query_id, text=None):
        self.answers.append(text)

    def get_updates(self, offset, timeout=25):
        return []


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.data = self.base / "data"
        self.courses_file = self.base / "courses.json"
        self.courses_file.write_text(
            json.dumps(
                [
                    {
                        "title": "Pancasila",
                        "url": "https://ethol.pens.ac.id/mahasiswa/matakuliah/221044",
                    }
                ]
            ),
            encoding="utf-8",
        )
        (self.base / "mode.json").write_text('{"mode": "auto"}', encoding="utf-8")

        env = {
            "PENS_USERNAME": "user@example.edu",
            "PENS_PASSWORD": "password",
            "TELEGRAM_TOKEN": "123456:" + "A" * 40,
            "TELEGRAM_CHAT_ID": "1",
            "PENS_COURSES_FILE": str(self.courses_file),
            "PENS_DATA_DIR": str(self.data),
            "PENS_WINDOW_START": "00:00:00",
            "PENS_WINDOW_END": "23:59:59",
            "PENS_WEEKDAYS_ONLY": "0",
        }
        self.settings = load_settings(self.base, environ=env)
        self.courses = parse_courses(self.settings.courses_file)
        self.store = StateStore(self.settings.state_file)
        self.app = App(self.settings, self.courses, self.store)
        self.app.ethol = FakeEthol({221044: {"key": "KEY-1", "jenisSchema": 4}})
        self.app.telegram = FakeTelegram()

    def test_auto_submits_once_then_marks_done(self):
        self.app._cycle()
        self.assertEqual(self.app.ethol.submissions, [221044])
        self.assertEqual(self.store.get_entry("221044:KEY-1").status, DONE)

        self.app._cycle()
        self.assertEqual(self.app.ethol.submissions, [221044])
        self.assertTrue(
            any("PRESENSI SUKSES" in m["text"] for m in self.app.telegram.messages)
        )

    def test_manual_prompts_once_and_waits_for_button(self):
        self.app._set_mode("manual")
        self.app._cycle()
        self.assertEqual(self.app.ethol.submissions, [])
        self.assertEqual(len(self.app.telegram.messages), 1)
        self.assertIn("PRESENSI TERBUKA", self.app.telegram.messages[0]["text"])

        self.app._cycle()
        self.assertEqual(len(self.app.telegram.messages), 1)

    def test_callback_submits_and_edits_message(self):
        self.app._set_mode("manual")
        self.app._cycle()

        self.app.telegram.messages.clear()
        self.app.telegram.edits.clear()
        query = {
            "id": "1",
            "data": "absen_221044",
            "message": {"chat": {"id": "1"}, "message_id": 55},
        }
        self.app._handle_callback(query)

        self.assertEqual(self.app.ethol.submissions, [221044])
        self.assertTrue(
            any("PRESENSI SUKSES" in edit["text"] for edit in self.app.telegram.edits)
        )
        self.assertEqual(self.store.get_entry("221044:KEY-1").status, DONE)

    def test_callback_ignore_marks_terminal(self):
        self.app._set_mode("manual")
        self.app._cycle()

        query = {
            "id": "2",
            "data": "ignore_221044",
            "message": {"chat": {"id": "1"}, "message_id": 56},
        }
        self.app._handle_callback(query)
        self.assertEqual(self.store.get_entry("221044:KEY-1").status, "ignored")

    def test_dry_run_does_not_submit_or_send(self):
        app = App(
            self.settings, self.courses, self.store, dry_run=True
        )
        app.ethol = FakeEthol({221044: {"key": "KEY-1", "jenisSchema": 4}})
        app.telegram = FakeTelegram()

        app._cycle()
        self.assertEqual(app.ethol.submissions, [])
        self.assertEqual(app.telegram.messages, [])

    def test_auth_failure_is_recorded(self):
        self.app.ethol.auth_error = AuthError("login gagal")
        self.app._cycle()
        self.assertEqual(self.app.health["auth_failures"], 1)
        self.assertIsNotNone(self.app.health["last_error"])


if __name__ == "__main__":
    unittest.main()