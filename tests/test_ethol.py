# -*- coding: utf-8 -*-

import re
import unittest

import requests

from auto_presensi.ethol import AuthError, EtholClient, TransientError
from auto_presensi.logic import Course

CAS_URL = (
    "https://login.pens.ac.id/cas/login?service="
    "https%3A%2F%2Fethol.pens.ac.id%2Fapi%2Fauth%2Fcas-callback"
)
LOGIN_HTML = (
    '<form><input name="lt" value="LT-123">'
    '<input name="execution" value="E-456">'
    '<input name="_eventId" value="account_login"></form>'
)
COURSE = Course(
    221044,
    "Pancasila",
    "https://ethol.pens.ac.id/mahasiswa/matakuliah/221044",
)


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text="", url=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else (
            __import__("json").dumps(payload) if payload is not None else ""
        )
        self.url = url

    def json(self):
        if self._payload is None:
            raise ValueError("bukan JSON")
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)


class Router:
    def __init__(self):
        self.rules = []
        self.calls = []

    def add(self, method, pattern, handler):
        self.rules.append((method, re.compile(pattern), handler))

    def route(self, session, method, url, params=None):
        self.calls.append((method, url, params))
        for allowed_method, pattern, handler in self.rules:
            if allowed_method == method and pattern.search(url):
                response = handler(session, url, params)
                if not response.url:
                    response.url = url
                return response
        raise AssertionError(f"route tidak ada: {method} {url}")


class FakeSession:
    def __init__(self, router):
        self.router = router
        self.headers = {}
        self.cookies = requests.cookies.RequestsCookieJar()
        self.last_post_payload = None

    def get(self, url, params=None, timeout=None, allow_redirects=True):
        return self.router.route(self, "GET", url, params)

    def post(self, url, data=None, json=None, timeout=None, allow_redirects=True):
        if json is not None:
            self.last_post_payload = json
        return self.router.route(self, "POST", url, data)


def make_client(router):
    return EtholClient(
        "https://ethol.pens.ac.id",
        "user@example.edu",
        "password",
        session_factory=lambda: FakeSession(router),
        log=lambda _message: None,
    )


def add_login_routes(router, nomor="12345", fail=False):
    def get_login(session, url, params):
        return FakeResponse(200, text=LOGIN_HTML, url=url)

    def post_login(session, url, data):
        if not fail:
            session.cookies.set("token", "token-abc")
        return FakeResponse(200, text="ok", url=url)

    def validate(session, url, params):
        return FakeResponse(200, {"nomor": nomor}, url=url)

    router.add("GET", re.escape(CAS_URL), get_login)
    router.add("POST", re.escape(CAS_URL), post_login)
    router.add("GET", "/api/auth/validasi-token", validate)


def add_active(router, payload, status=200):
    def handler(session, url, params):
        return FakeResponse(status, payload, url=url)

    router.add("GET", "/api/presensi/aktif-kuliah", handler)


class LoginTests(unittest.TestCase):
    def test_login_success_extracts_nomor(self):
        router = Router()
        add_login_routes(router, nomor="9001")
        client = make_client(router)
        client.login()
        self.assertEqual(client.mahasiswa_nomor, "9001")

    def test_login_without_token_cookie_raises_auth_error(self):
        router = Router()
        add_login_routes(router, fail=True)
        client = make_client(router)
        with self.assertRaises(AuthError):
            client.login()

    def test_login_when_cas_returns_500_is_transient(self):
        router = Router()

        def boom(session, url, params):
            return FakeResponse(500, url=url)

        router.add("GET", re.escape(CAS_URL), boom)
        client = make_client(router)
        with self.assertRaises(TransientError):
            client.login()


class SubmitTests(unittest.TestCase):
    def _client_with_active(self, router, active_payload, post_payload):
        add_login_routes(router)
        add_active(router, active_payload)
        router.add(
            "GET",
            "/api/kuliah/by-kuliah-js",
            lambda s, u, p: FakeResponse(200, [{"kuliah_asal": 999}], url=u),
        )
        router.add(
            "POST",
            "/api/presensi/mahasiswa",
            lambda s, u, p: FakeResponse(200, post_payload, url=u),
        )
        return make_client(router)

    def test_submit_success_payload(self):
        router = Router()
        client = self._client_with_active(
            router,
            [{"key": "KEY-1", "jenisSchema": 4}],
            {"sukses": True, "pesan": "berhasil"},
        )
        result = client.submit(COURSE)
        self.assertEqual(result.status, "ok")
        payload = client._session.last_post_payload
        self.assertEqual(payload["kuliah"], 221044)
        self.assertEqual(payload["key"], "KEY-1")
        self.assertEqual(payload["mahasiswa"], "12345")
        self.assertEqual(payload["kuliah_asal"], 999)
        self.assertEqual(payload["jenis_schema"], 4)

    def test_submit_already_present(self):
            router = Router()
            client = self._client_with_active(
                router,
                [{"key": "KEY-1", "jenisSchema": 4}],
                {"sukses": False, "pesan": "Anda sudah melakukan presensi"},
            )
            self.assertEqual(client.submit(COURSE).status, "already")

    def test_submit_already_doing_this_session(self):
            router = Router()
            client = self._client_with_active(
                router,
                [{"key": "KEY-1", "jenisSchema": 4}],
                {
                    "sukses": False,
                    "pesan": "Anda sudah melakukan di sesi kuliah ini",
                },
            )
            self.assertEqual(client.submit(COURSE).status, "already")

    def test_submit_rejected(self):
        router = Router()
        client = self._client_with_active(
            router,
            [{"key": "KEY-1", "jenisSchema": 4}],
            {"sukses": False, "pesan": "Jangan lewat kelas"},
        )
        self.assertEqual(client.submit(COURSE).status, "rejected")

    def test_submit_without_sukses_field_is_error(self):
        router = Router()
        client = self._client_with_active(
            router,
            [{"key": "KEY-1", "jenisSchema": 4}],
            {"pesan": "ada yang aneh"},
        )
        self.assertEqual(client.submit(COURSE).status, "error")

    def test_submit_when_session_closed(self):
        router = Router()
        client = self._client_with_active(router, [], {"sukses": True})
        self.assertEqual(client.submit(COURSE).status, "error")

    def test_submit_without_key_is_error(self):
        router = Router()
        client = self._client_with_active(
            router, [{"jenisSchema": 4}], {"sukses": True}
        )
        self.assertEqual(client.submit(COURSE).status, "error")

    def test_fetch_active_none_for_empty_list(self):
        router = Router()
        add_login_routes(router)
        add_active(router, [])
        client = make_client(router)
        self.assertIsNone(client.fetch_active(COURSE))

    def test_fetch_active_500_is_transient(self):
        router = Router()
        add_login_routes(router)
        add_active(router, None, status=500)
        client = make_client(router)
        with self.assertRaises(TransientError):
            client.fetch_active(COURSE)

    def test_submit_relogin_once_on_401(self):
        router = Router()
        add_login_routes(router)
        calls = {"active": 0}

        def active(session, url, params):
            calls["active"] += 1
            if calls["active"] == 1:
                return FakeResponse(401, url=url)
            return FakeResponse(200, [{"key": "KEY-2", "jenisSchema": 4}], url=url)

        router.add("GET", "/api/presensi/aktif-kuliah", active)
        router.add(
            "GET",
            "/api/kuliah/by-kuliah-js",
            lambda s, u, p: FakeResponse(200, [{"kuliah_asal": 221044}], url=u),
        )
        router.add(
            "POST",
            "/api/presensi/mahasiswa",
            lambda s, u, p: FakeResponse(200, {"sukses": True}, url=u),
        )
        client = make_client(router)
        self.assertEqual(client.submit(COURSE).status, "ok")
        self.assertEqual(calls["active"], 2)


if __name__ == "__main__":
    unittest.main()