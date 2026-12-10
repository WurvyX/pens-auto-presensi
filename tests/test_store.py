# -*- coding: utf-8 -*-

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from auto_presensi.store import (
    DONE,
    GAVE_UP,
    IGNORED,
    IN_FLIGHT,
    PROMPTED,
    Entry,
    StateStore,
)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "state.json"
        self.store = StateStore(self.path, retention_days=7)
        self.now = 1_800_000_000.0

    def claim(self, key, **overrides):
        params = {
            "now": self.now,
            "max_attempts": 3,
            "retry_delay": 90,
            "manual_mode": False,
        }
        params.update(overrides)
        return self.store.claim(key, **params)

    def test_first_claim_succeeds(self):
        self.assertTrue(self.claim("1:k1"))
        entry = self.store.get_entry("1:k1")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.attempts, 1)
        self.assertEqual(entry.status, IN_FLIGHT)

    def test_retry_delay_blocks_second_claim(self):
        self.assertTrue(self.claim("1:k1"))
        self.assertFalse(self.claim("1:k1"))
        self.assertTrue(self.claim("1:k1", now=self.now + 91))

    def test_max_attempts_blocks_further_claims(self):
        self.assertTrue(self.claim("1:k1", max_attempts=2))
        self.assertTrue(self.claim("1:k1", max_attempts=2, now=self.now + 1000))
        self.assertFalse(self.claim("1:k1", max_attempts=2, now=self.now + 2000))

    def test_terminal_states_block_claim(self):
        cases = (
            (DONE, lambda store: store.mark_done("1:k1")),
            (GAVE_UP, lambda store: store.mark_gave_up("1:k1")),
            (IGNORED, lambda store: store.mark_ignored("1:k1")),
        )
        for status, apply in cases:
            with self.subTest(status=status):
                self.path.unlink(missing_ok=True)
                store = StateStore(self.path)
                apply(store)
                store.save()
                reloaded = StateStore(self.path)
                self.assertFalse(
                    reloaded.claim(
                        "1:k1",
                        now=self.now,
                        max_attempts=3,
                        retry_delay=90,
                        manual_mode=False,
                    )
                )

    def test_manual_prompts_only_once(self):
        self.assertTrue(self.claim("1:k1", manual_mode=True))
        self.store.mark_prompted("1:k1", self.now)
        self.assertFalse(self.claim("1:k1", manual_mode=True))
        self.assertTrue(
            self.claim("1:k1", manual_mode=True, allow_prompted=True)
        )

    def test_manual_failure_can_prompt_again(self):
        self.assertTrue(self.claim("1:k1", manual_mode=True))
        self.store.mark_prompted("1:k1", self.now)
        self.store.mark_failed("1:k1")
        self.assertTrue(self.claim("1:k1", manual_mode=True, now=self.now + 1000))

    def test_release_allows_retry_without_consuming_attempt(self):
        self.assertTrue(self.claim("1:k1"))
        self.store.release("1:k1")
        entry = self.store.get_entry("1:k1")
        self.assertEqual(entry.attempts, 0)
        self.assertEqual(entry.status, "pending")
        self.assertTrue(self.claim("1:k1", now=self.now + 91))

    def test_save_and_load_roundtrip(self):
        self.assertTrue(self.claim("1:k1"))
        self.store.mark_done("1:k1")
        self.store.offset = 42
        self.store.save()

        reloaded = StateStore(self.path)
        entry = reloaded.get_entry("1:k1")
        self.assertIsNotNone(entry)
        self.assertEqual(entry.status, DONE)
        self.assertEqual(reloaded.offset, 42)

    def test_corrupt_state_is_archived(self):
        self.path.write_text("{not json", encoding="utf-8")
        store = StateStore(self.path)
        self.assertEqual(store.entries, {})
        backups = list(Path(self.tmp.name).glob("state.json.corrupt-*"))
        self.assertEqual(len(backups), 1)

    def test_prune_removes_old_entries(self):
        self.store.entries["old"] = Entry(
            attempts=1, last_attempt=self.now - 10 * 86400
        )
        self.store.entries["new"] = Entry(attempts=1, last_attempt=self.now - 100)
        self.store.prune(self.now)
        self.assertIsNone(self.store.get_entry("old"))
        self.assertIsNotNone(self.store.get_entry("new"))

    def test_save_leaves_no_tmp_files(self):
        self.assertTrue(self.claim("1:k1"))
        self.store.save()
        leftovers = [
            path for path in Path(self.tmp.name).iterdir() if path.suffix == ".tmp"
        ]
        self.assertEqual(leftovers, [])

    def test_json_is_valid(self):
        self.assertTrue(self.claim("1:k1"))
        self.store.save()
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertIn("1:k1", data["entries"])


if __name__ == "__main__":
    unittest.main()