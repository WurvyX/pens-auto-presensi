# -*- coding: utf-8 -*-

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from auto_presensi.config import ConfigError, load_settings

VALID_ENV = {
    "PENS_USERNAME": "user@example.edu",
    "PENS_PASSWORD": "rahasia",
    "TELEGRAM_TOKEN": "123456:" + "A" * 40,
    "TELEGRAM_CHAT_ID": "12345",
}


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_missing_password_raises(self):
        env = {key: value for key, value in VALID_ENV.items() if key != "PENS_PASSWORD"}
        with self.assertRaises(ConfigError):
            load_settings(self.base, environ=env)

    def test_invalid_token_raises(self):
        env = dict(VALID_ENV, TELEGRAM_TOKEN="bukan-token")
        with self.assertRaises(ConfigError):
            load_settings(self.base, environ=env)

    def test_invalid_chat_id_raises(self):
        env = dict(VALID_ENV, TELEGRAM_CHAT_ID="abc")
        with self.assertRaises(ConfigError):
            load_settings(self.base, environ=env)

    def test_invalid_window_raises(self):
        env = dict(VALID_ENV, PENS_WINDOW_START="25:00")
        with self.assertRaises(ConfigError):
            load_settings(self.base, environ=env)

    def test_dotenv_fills_missing_values(self):
        (self.base / ".env").write_text(
            "PENS_USERNAME=from-dotenv@example.edu\n", encoding="utf-8"
        )
        env = {key: value for key, value in VALID_ENV.items() if key != "PENS_USERNAME"}
        settings = load_settings(self.base, environ=env)
        self.assertEqual(settings.pens_username, "from-dotenv@example.edu")

    def test_existing_env_wins_over_dotenv(self):
        (self.base / ".env").write_text(
            "PENS_USERNAME=from-dotenv@example.edu\n", encoding="utf-8"
        )
        settings = load_settings(
            self.base, environ=dict(VALID_ENV, PENS_USERNAME="from-env@example.edu")
        )
        self.assertEqual(settings.pens_username, "from-env@example.edu")

    def test_relative_paths_resolve_against_base(self):
        (self.base / "courses.json").write_text("[]", encoding="utf-8")
        settings = load_settings(self.base, environ=dict(VALID_ENV))
        self.assertEqual(settings.courses_file, self.base / "courses.json")
        self.assertEqual(settings.data_dir, self.base / "data")
        self.assertEqual(settings.mode_file, self.base / "mode.json")


if __name__ == "__main__":
    unittest.main()