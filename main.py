#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CLI utama PENS Auto Presensi."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from auto_presensi import __version__
from auto_presensi.app import App
from auto_presensi.config import ConfigError, load_settings
from auto_presensi.logic import CourseError, parse_courses
from auto_presensi.store import StateStore

LOG = logging.getLogger("presensi")


def setup_logging(log_file: Path) -> None:
    if getattr(setup_logging, "_done", False):
        return
    log_file.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    root.addHandler(stream)

    file_handler = RotatingFileHandler(
        log_file, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    setup_logging._done = True  # type: ignore[attr-defined]


class InstanceLock:
    """Lock proses tunggal yang otomatis lepas saat proses mati."""

    def __init__(self, path: Path):
        self.path = path
        self._handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self.path, "a+b")
        try:
            self._handle.seek(0)
            self._handle.write(b"\0")
            self._handle.flush()
            self._handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._handle.close()
            self._handle = None
            raise SystemExit(
                "Instance lain sudah berjalan. Matikan proses lama dulu."
            )
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PENS Auto Presensi (versi aman)")
    parser.add_argument(
        "--once",
        action="store_true",
        help="jalankan satu siklus pemantauan lalu keluar",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="jangan kirim/presensi; hanya catat yang akan dilakukan",
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=None,
        help="berhenti setelah N menit",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Konfigurasi salah: {exc}", file=sys.stderr)
        return 2

    setup_logging(settings.log_file)
    LOG.info(
        "starting PENS Auto Presensi %s (dry_run=%s)",
        __version__,
        args.dry_run,
    )

    try:
        courses = parse_courses(settings.courses_file)
    except CourseError as exc:
        LOG.error("daftar mata kuliah tidak valid: %s", exc)
        return 2

    store = StateStore(settings.state_file, retention_days=settings.retention_days)
    app = App(settings, courses, store, dry_run=args.dry_run)

    try:
        with InstanceLock(settings.data_dir / "main.lock"):
            if args.once:
                app._cycle()
                LOG.info("satu siklus selesai")
                return 0

            if args.duration:
                threading.Timer(args.duration * 60, app.stop_event.set).start()

            def _handle_signal(signum, _frame) -> None:
                LOG.info("sinyal %s diterima, mematikan", signum)
                app.stop_event.set()

            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    signal.signal(sig, _handle_signal)
                except (ValueError, OSError):
                    pass

            app.run_forever()
    except SystemExit:
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())