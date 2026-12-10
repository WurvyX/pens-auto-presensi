# -*- coding: utf-8 -*-

import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from auto_presensi.logic import (
    CourseError,
    in_window,
    parse_courses,
    parse_hms,
    should_run_now,
)


def moment(hour, minute, second=0, day=10, month=12, year=2026):
    # 10 Des 2026 adalah hari Kamis.
    return datetime(year, month, day, hour, minute, second)


class WindowTests(unittest.TestCase):
    def test_boundaries_are_inclusive(self):
        self.assertTrue(in_window(moment(7, 44, 59), "07:45:00", "17:15:00") is False)
        self.assertTrue(in_window(moment(7, 45, 0), "07:45:00", "17:15:00"))
        self.assertTrue(in_window(moment(17, 15, 0), "07:45:00", "17:15:00"))
        self.assertFalse(in_window(moment(17, 15, 1), "07:45:00", "17:15:00"))

    def test_weekend_is_skipped(self):
        # 12 Des 2026 adalah Sabtu.
        self.assertFalse(
            should_run_now(moment(12, 0, day=12), "07:45:00", "17:15:00")
        )
        self.assertTrue(
            should_run_now(moment(12, 0, day=11), "07:45:00", "17:15:00")
        )

    def test_overnight_window(self):
        self.assertTrue(in_window(moment(23, 0), "22:00", "01:00"))
        self.assertTrue(in_window(moment(0, 30), "22:00", "01:00"))
        self.assertFalse(in_window(moment(12, 0), "22:00", "01:00"))

    def test_parse_hms_accepts_two_parts(self):
        self.assertEqual(parse_hms("08:00"), (8, 0, 0))
        self.assertEqual(parse_hms("08:09:05"), (8, 9, 5))
        with self.assertRaises(ValueError):
            parse_hms("24:00")
        with self.assertRaises(ValueError):
            parse_hms("08:60")


class CourseListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "courses.json"

    def write(self, payload):
        self.path.write_text(payload, encoding="utf-8")

    def test_valid_list(self):
        self.write(
            '[{"title": "Pancasila", "url": "https://ethol.pens.ac.id/mahasiswa/matakuliah/221044"}]'
        )
        courses = parse_courses(self.path)
        self.assertEqual(len(courses), 1)
        self.assertEqual(courses[0].id, 221044)
        self.assertEqual(courses[0].title, "Pancasila")

    def test_duplicate_id_rejected(self):
        self.write(
            '[{"title": "A", "url": ".../matakuliah/111"},'
            ' {"title": "B", "url": ".../matakuliah/111"}]'
        )
        with self.assertRaises(CourseError):
            parse_courses(self.path)

    def test_url_without_id_rejected(self):
        self.write('[{"title": "A", "url": "https://ethol.pens.ac.id/mahasiswa"}]')
        with self.assertRaises(CourseError):
            parse_courses(self.path)

    def test_empty_list_rejected(self):
        self.write("[]")
        with self.assertRaises(CourseError):
            parse_courses(self.path)

    def test_invalid_json_rejected(self):
        self.write("{not json")
        with self.assertRaises(CourseError):
            parse_courses(self.path)

    def test_missing_file_rejected(self):
        with self.assertRaises(CourseError):
            parse_courses(Path(self.tmp.name) / "nope.json")


if __name__ == "__main__":
    unittest.main()