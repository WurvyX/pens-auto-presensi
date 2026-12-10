# -*- coding: utf-8 -*-
"""State runtime dengan penulisan atomik.

State berisi daftar sesi yang sudah diproses dan offset Telegram.
Tulisan selalu lewat file sementara + os.replace, jadi proses yang dimatikan
tidak meninggalkan JSON rusak.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

DONE = "done"
FAILED = "failed"
IN_FLIGHT = "inflight"
PROMPTED = "prompted"
GAVE_UP = "gave_up"
IGNORED = "ignored"
TERMINAL = {DONE, GAVE_UP, IGNORED}


@dataclass
class Entry:
    attempts: int = 0
    last_attempt: float = 0.0
    prompted_at: float = 0.0
    status: str = "pending"


def write_json_atomic(path: Path, payload: dict) -> None:
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    _atomic_write(path, text)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


class StateStore:
    def __init__(self, path: Path, retention_days: int = 7):
        self.path = Path(path)
        self.retention_days = retention_days
        self.entries: dict[str, Entry] = {}
        self.offset = 0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # Jangan memakai state rusak: simpan salinan dan mulai bersih.
            backup = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
            try:
                self.path.replace(backup)
            except OSError:
                pass
            return
        if not isinstance(raw, dict):
            return

        offset = raw.get("offset")
        if isinstance(offset, (int, float)):
            self.offset = int(offset)

        entries = raw.get("entries")
        if not isinstance(entries, dict):
            return
        for key, value in entries.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            try:
                self.entries[key] = Entry(
                    attempts=int(value.get("attempts", 0)),
                    last_attempt=float(value.get("last_attempt") or 0),
                    prompted_at=float(value.get("prompted_at") or 0),
                    status=str(value.get("status", "pending")),
                )
            except (TypeError, ValueError):
                continue

    def get_entry(self, key: str) -> Entry | None:
        return self.entries.get(key)

    def claim(
        self,
        key: str,
        *,
        now: float,
        max_attempts: int,
        retry_delay: int,
        manual_mode: bool,
        allow_prompted: bool = False,
    ) -> bool:
        """Ambil hak menangani sesi sekali, sekuensial dan tahan banting.

        Klaim terjadi di dalam satu proses dan memakai kunci yang sama untuk
        setiap percobaan, sehingga tidak ada dobel eksekusi.
        """
        entry = self.entries.get(key)
        if entry is not None:
            if entry.status in TERMINAL:
                return False
            if entry.attempts >= max_attempts:
                return False
            if allow_prompted:
                pass
            else:
                if manual_mode and entry.prompted_at and entry.status == PROMPTED:
                    return False
                if entry.last_attempt and (now - entry.last_attempt) < retry_delay:
                    return False

        entry = self.entries.setdefault(key, Entry())
        entry.attempts += 1
        entry.last_attempt = now
        entry.status = IN_FLIGHT
        return True

    def release(self, key: str) -> None:
        """Batalkan klaim karena error sementara; sesi tetap bisa dicoba lagi."""
        entry = self.entries.get(key)
        if entry is None or entry.status != IN_FLIGHT:
            return
        entry.attempts = max(0, entry.attempts - 1)
        entry.status = "pending"
        # last_attempt sengaja dipertahankan sebagai jeda mundur.

    def mark_prompted(self, key: str, now: float) -> None:
        entry = self.entries.setdefault(key, Entry())
        entry.prompted_at = now
        entry.status = PROMPTED

    def mark_done(self, key: str) -> None:
        self.entries.setdefault(key, Entry()).status = DONE

    def mark_failed(self, key: str) -> None:
        entry = self.entries.setdefault(key, Entry())
        if entry.status in (IN_FLIGHT, "pending", FAILED, PROMPTED):
            entry.status = FAILED

    def mark_gave_up(self, key: str) -> None:
        self.entries.setdefault(key, Entry()).status = GAVE_UP

    def mark_ignored(self, key: str) -> None:
        self.entries.setdefault(key, Entry()).status = IGNORED

    def prune(self, now: float) -> None:
        cutoff = now - self.retention_days * 86400
        self.entries = {
            key: entry
            for key, entry in self.entries.items()
            if max(entry.last_attempt, entry.prompted_at) >= cutoff
        }

    def save(self) -> None:
        payload = {
            "version": 1,
            "offset": self.offset,
            "entries": {
                key: asdict(entry) for key, entry in sorted(self.entries.items())
            },
        }
        write_json_atomic(self.path, payload)