# -*- coding: utf-8 -*-
"""Logika bisnis: jadwal, daftar mata kuliah, dan tampilan waktu WIB."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

WIB = timezone(timedelta(hours=7), "WIB")


class CourseError(ValueError):
    """Daftar mata kuliah tidak valid."""


@dataclass(frozen=True)
class Course:
    id: int
    title: str
    url: str


_COURSE_ID_RE = re.compile(r"/matakuliah/(\d+)/?")


def parse_courses(path: Path) -> list[Course]:
    """Baca daftar mata kuliah dan validasi formatnya.

    Fail-fast: lebih baik berhenti saat start daripada mengeksekusi salah kuliah.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CourseError(f"File daftar mata kuliah tidak ditemukan: {path}") from exc
    except json.JSONDecodeError as exc:
        raise CourseError(
            f"JSON daftar mata kuliah tidak valid ({path}:{exc.lineno}): {exc.msg}"
        ) from exc

    if not isinstance(raw, list):
        raise CourseError("Daftar mata kuliah harus berupa JSON array.")

    courses: list[Course] = []
    seen: set[int] = set()
    for index, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise CourseError(f"Entri ke-{index} harus object JSON.")
        title = str(item.get("title", "")).strip()
        url = str(item.get("url", "")).strip()
        if not title or not url:
            raise CourseError(f"Entri ke-{index} perlu field 'title' dan 'url'.")
        match = _COURSE_ID_RE.search(url)
        if not match:
            raise CourseError(f"Entri ke-{index} URL tidak memuat /matakuliah/<id>: {url}")
        course_id = int(match.group(1))
        if course_id in seen:
            raise CourseError(f"ID mata kuliah duplikat: {course_id}")
        seen.add(course_id)
        courses.append(Course(course_id, title, url))

    if not courses:
        raise CourseError("Daftar mata kuliah kosong.")
    return courses


def now_wib() -> datetime:
    return datetime.now(WIB)


def parse_hms(value: str) -> tuple[int, int, int]:
    parts = str(value).strip().split(":")
    if len(parts) == 2:
        parts.append("0")
    if len(parts) != 3:
        raise ValueError(f"Harus HH:MM(:SS), dapat '{value}'.")
    hour, minute, second = (int(part) for part in parts)
    if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= second < 60):
        raise ValueError(f"Waktu di luar rentang: '{value}'.")
    return hour, minute, second


def in_window(moment: datetime, start: str, end: str) -> bool:
    """Cek batas waktu dengan presisi menit:detik.

    Mendukung window yang melewati midnight (mis. 22:00-01:00).
    """
    current = (moment.hour, moment.minute, moment.second)
    start_t = parse_hms(start)
    end_t = parse_hms(end)
    if start_t <= end_t:
        return start_t <= current <= end_t
    return current >= start_t or current <= end_t


def should_run_now(
    moment: datetime,
    start: str,
    end: str,
    weekdays_only: bool = True,
) -> bool:
    if weekdays_only and moment.weekday() >= 5:
        return False
    return in_window(moment, start, end)


def format_wib(moment: datetime | None) -> str:
    if moment is None:
        return "belum pernah"
    return moment.astimezone(WIB).strftime("%d %b %Y, %H:%M:%S WIB")