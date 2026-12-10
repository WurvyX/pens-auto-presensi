# -*- coding: utf-8 -*-
"""Klien HTTP untuk portal ETHOL PENS.

Modul ini tidak menyimpan kredensial dan tidak menulis payload presensi ke log.
Semua error dipetakan ke AuthError (harus login ulang) atau TransientError
(sebaiknya dicoba lagi).
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Literal

import requests

from .config import CAS_LOGIN_URL
from .logic import Course

PRESENSI_SCHEMA = 4
TOKEN_REFRESH_SECONDS = 600
REQUEST_TIMEOUT = 10
LOGIN_TIMEOUT = 20


class EtholError(RuntimeError):
    """Kesalahan keduanya yang tidak bisa langsung diulang."""


class AuthError(EtholError):
    """Sesi tidak valid; login ulang diperlukan."""


class TransientError(EtholError):
    """Kesalahan sementara; sebaiknya dicoba lagi nanti."""


ResultStatus = Literal["ok", "already", "rejected", "error"]


@dataclass(frozen=True)
class SubmitResult:
    status: ResultStatus
    message: str = ""


_ALREADY_RE = re.compile(
    r"(sudah\s+(?:melakukan|melaksanakan|menyelesaikan)\s+presensi"
    r"|presensi\s+(?:sudah|telah)\s+(?:dilakukan|diisi|dibuat)"
    r"|sudah\s+absen"
    r"|already\s+(?:submitted|present|done))",
    re.I,
)


def _hidden_field(html: str, name: str) -> str:
    """Baca field input tersembunyi lt/execution/_eventId dari halaman CAS."""
    pattern = (
        rf'name\s*=\s*["\']{re.escape(name)}["\'][^>]*?'
        rf'value\s*=\s*["\']([^"\']*)["\']'
    )
    match = re.search(pattern, html, re.I | re.S)
    if match:
        return match.group(1)
    pattern = (
        rf'value\s*=\s*["\']([^"\']*)["\'][^>]*?'
        rf'name\s*=\s*["\']{re.escape(name)}["\']'
    )
    match = re.search(pattern, html, re.I | re.S)
    return match.group(1) if match else ""


def _extract_nomor(response: requests.Response) -> str | None:
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("nomor", "nim", "mahasiswa_nomor"):
        value = data.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _raise_for_http(response: requests.Response, *, context: str) -> None:
    if response.status_code == 429:
        raise TransientError(f"{context}: rate limit (429)")
    if response.status_code >= 500:
        raise TransientError(f"{context}: HTTP {response.status_code}")
    if response.status_code != 200:
        raise EtholError(f"{context}: HTTP {response.status_code}")


class EtholClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        timeout: int = REQUEST_TIMEOUT,
        session_factory: Callable[[], requests.Session] | None = None,
        log: Callable[[str], None] | None = None,
    ):
        self._base = base_url.rstrip("/")
        self._username = username
        self._password = password
        self._timeout = timeout
        self._factory = session_factory or requests.Session
        self._log = log or (lambda _message: None)
        self._session: requests.Session | None = None
        self._logged_in_at = 0.0
        self.mahasiswa_nomor: str | None = None
        self._lock = threading.Lock()

    def _new_session(self) -> requests.Session:
        session = self._factory()
        session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
                ),
                "Accept": "application/json, text/plain, */*",
            }
        )
        return session

    def login(self) -> None:
        """Login CAS SSO lalu verifikasi token ETHOL."""
        with self._lock:
            if self._session is None:
                self._session = self._new_session()
            session = self._session

            try:
                response = session.get(CAS_LOGIN_URL, timeout=LOGIN_TIMEOUT)
                if response.status_code in (401, 403):
                    raise AuthError(f"login CAS HTTP {response.status_code}")
                if response.status_code >= 500:
                    raise TransientError(f"login CAS HTTP {response.status_code}")
                response.raise_for_status()

                payload = {
                    "username": self._username,
                    "password": self._password,
                    "lt": _hidden_field(response.text, "lt"),
                    "_eventId": _hidden_field(response.text, "_eventId") or "submit",
                    "submit": "LOGIN",
                }
                execution = _hidden_field(response.text, "execution")
                if execution:
                    payload["execution"] = execution

                session.post(
                    response.url,
                    data=payload,
                    timeout=LOGIN_TIMEOUT * 2,
                    allow_redirects=True,
                )
                if "token" not in session.cookies.get_dict():
                    raise AuthError("login CAS tidak menghasilkan cookie token")

                token_response = session.get(
                    f"{self._base}/api/auth/validasi-token",
                    timeout=self._timeout,
                )
                if token_response.status_code != 200:
                    raise AuthError(
                        f"validasi token gagal (HTTP {token_response.status_code})"
                    )
                nomor = _extract_nomor(token_response)
                if not nomor:
                    raise AuthError(
                        "respons validasi-token tidak memuat nomor mahasiswa"
                    )
                self.mahasiswa_nomor = nomor
                self._logged_in_at = time.time()
                self._log("login ETHOL berhasil")
            except requests.RequestException as exc:
                raise TransientError(f"jaringan saat login: {exc}") from exc

    def _ensure_session(self) -> None:
        if self._session is None or self.mahasiswa_nomor is None:
            self.login()
            return
        if time.time() - self._logged_in_at > TOKEN_REFRESH_SECONDS:
            self.login()

    def fetch_active(self, course: Course) -> dict | None:
        """Kembalikan sesi aktif satu kuliah, atau None bila tidak ada."""
        self._ensure_session()
        session = self._session
        if session is None:
            raise AuthError("sesi belum siap")

        url = f"{self._base}/api/presensi/aktif-kuliah"
        params = {"kuliah": course.id, "jenis_schema": PRESENSI_SCHEMA}

        def get() -> requests.Response:
            return session.get(url, params=params, timeout=self._timeout)

        try:
            response = get()
        except requests.RequestException as exc:
            raise TransientError(f"koneksi gagal cek sesi {course.id}: {exc}") from exc

        if response.status_code in (401, 403):
            self.login()
            try:
                response = get()
            except requests.RequestException as exc:
                raise TransientError(
                    f"koneksi gagal cek sesi {course.id}: {exc}"
                ) from exc
            if response.status_code in (401, 403):
                raise AuthError(
                    f"sesi ditolak (HTTP {response.status_code}) setelah login ulang"
                )

        _raise_for_http(response, context=f"cek sesi {course.id}")
        try:
            data = response.json()
        except ValueError as exc:
            raise EtholError(f"respons bukan JSON untuk kuliah {course.id}") from exc

        if isinstance(data, dict):
            data = data.get("data") or data.get("items") or []
        if not isinstance(data, list) or not data:
            return None
        first = data[0]
        return first if isinstance(first, dict) else None

    def submit(self, course: Course) -> SubmitResult:
        """Kirim presensi untuk satu kuliah. Tidak menulis payload ke log."""
        self._ensure_session()
        aktif = self.fetch_active(course)
        if not aktif:
            return SubmitResult("error", "sesi tidak lagi aktif")

        key = aktif.get("key")
        if not key:
            return SubmitResult("error", "respons sesi tidak memuat 'key'")
        schema = aktif.get("jenisSchema") or PRESENSI_SCHEMA
        kuliah_asal = course.id

        session = self._session
        if session is None:
            raise AuthError("sesi belum siap")

        try:
            kuliah_response = session.get(
                f"{self._base}/api/kuliah/by-kuliah-js",
                params={"kuliah": course.id, "jenisSchema": schema},
                timeout=self._timeout,
            )
            if kuliah_response.status_code == 200:
                data = kuliah_response.json()
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    kuliah_asal = data[0].get("kuliah_asal", course.id)
        except (requests.RequestException, ValueError):
            # Kuliah asal tidak wajib; kegagalan langkah ini tidak membatalkan presensi.
            pass

        payload = {
            "kuliah": course.id,
            "jenis_schema": schema,
            "mahasiswa": self.mahasiswa_nomor,
            "key": key,
            "kuliah_asal": kuliah_asal,
        }

        def post() -> requests.Response:
            return session.post(
                f"{self._base}/api/presensi/mahasiswa",
                json=payload,
                timeout=self._timeout * 2,
            )

        try:
            response = post()
        except requests.RequestException as exc:
            raise TransientError(f"koneksi saat kirim presensi: {exc}") from exc

        if response.status_code in (401, 403):
            self.login()
            try:
                response = post()
            except requests.RequestException as exc:
                raise TransientError(
                    f"koneksi saat kirim presensi: {exc}"
                ) from exc
            if response.status_code in (401, 403):
                return SubmitResult(
                    "error", f"HTTP {response.status_code} setelah login ulang"
                )

        if response.status_code == 429:
            return SubmitResult("error", "terlalu banyak permintaan (429)")
        if response.status_code >= 500:
            return SubmitResult("error", f"HTTP {response.status_code}")
        if response.status_code != 200:
            return SubmitResult("error", f"HTTP {response.status_code}")

        try:
            body = response.json()
        except ValueError:
            return SubmitResult("error", "respons bukan JSON")
        if not isinstance(body, dict):
            return SubmitResult("error", "respons tidak terduga")

        if body.get("sukses") is True:
            return SubmitResult("ok", str(body.get("pesan") or ""))
        if body.get("sukses") is False:
            message = str(body.get("pesan") or "")
            if _ALREADY_RE.search(message):
                return SubmitResult("already", message)
            return SubmitResult("rejected", message)
        return SubmitResult("error", "respons tanpa field 'sukses'")