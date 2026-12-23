"""The REST calls, made for real against a server on this machine."""

import http.client
import json
import os
import ssl
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from action import github_api


class _Handler(BaseHTTPRequestHandler):
    """Answers with the server's next ``(status, headers, body)``."""

    def _answer(self):
        size = int(self.headers.get("Content-Length") or 0)
        self.server.seen.append(
            (self.command, self.path, self.headers, self.rfile.read(size))
        )
        status, headers, body = self.server.answers.pop(0)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PATCH = do_DELETE = _answer

    def log_message(self, *_args):
        """Keep the test output clean."""


class TestRepository(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.server.answers, self.server.seen = [], []
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.host = f"http://127.0.0.1:{self.server.server_port}"
        env = {
            "GITHUB_API_URL": f"{self.host}/api/v3",
            "GITHUB_TOKEN": "token",
            "GITHUB_REPOSITORY": "owner/repo",
            "NO_PROXY": "127.0.0.1",
            "no_proxy": "127.0.0.1",
        }
        for patched in (patch.dict(os.environ, env), patch("time.sleep")):
            patched.start()
            self.addCleanup(patched.stop)
        self.repo = github_api.repository()

    def _answers(self, *answers):
        self.server.answers.extend(
            (
                status,
                headers,
                body if isinstance(body, bytes) else json.dumps(body).encode(),
            )
            for status, headers, body in answers
        )

    def test_a_call_sends_the_token_and_the_payload(self):
        self._answers((201, {}, {"id": 1}))
        got = self.repo.call("POST", "issues/1/comments", {"body": "✔ passed"})
        self.assertEqual(got, {"id": 1})
        [(method, path, headers, body)] = self.server.seen
        self.assertEqual(method, "POST")
        self.assertEqual(path, "/api/v3/repos/owner/repo/issues/1/comments")
        self.assertEqual(headers["Authorization"], "Bearer token")
        self.assertEqual(json.loads(body), {"body": "✔ passed"})

    def test_an_empty_answer_is_none(self):
        self._answers((204, {}, b""))
        self.assertIsNone(self.repo.call("DELETE", "issues/comments/1"))

    def test_every_reads_all_pages(self):
        first = list(range(github_api.PER_PAGE))
        self._answers((200, {}, first), (200, {}, [100]))
        self.assertEqual(self.repo.every("labels"), [*first, 100])
        paths = [path for _, path, _, _ in self.server.seen]
        self.assertTrue(paths[0].endswith("/labels?per_page=100&page=1"), paths)
        self.assertTrue(paths[1].endswith("/labels?per_page=100&page=2"), paths)

    def test_a_refusal_carries_the_status_and_the_reason(self):
        self._answers((403, {}, {"message": "Resource not accessible"}))
        with self.assertRaises(github_api.ApiError) as cm:
            self.repo.call("GET", "labels")
        self.assertEqual(cm.exception.status, 403)
        self.assertEqual(cm.exception.detail, "Resource not accessible")
        self.assertFalse(cm.exception.rate_limited)
        self.assertEqual(str(cm.exception), "HTTP 403: Resource not accessible")

    def test_a_refusal_that_is_no_json_object_still_reads(self):
        for body in (b"", b"<html>", b'"forbidden"'):
            with self.subTest(body=body):
                self._answers((403, {}, body))
                with self.assertRaises(github_api.ApiError) as cm:
                    self.repo.call("GET", "labels")
                self.assertEqual(str(cm.exception), "HTTP 403")

    def test_a_rate_limit_is_told_from_a_missing_permission(self):
        for headers, message in (
            ({"Retry-After": "3600"}, "Forbidden"),
            ({"X-RateLimit-Remaining": "0"}, "Forbidden"),
            ({}, "API rate limit exceeded"),
        ):
            with self.subTest(headers=headers, message=message):
                self._answers((403, headers, {"message": message}))
                with self.assertRaises(github_api.ApiError) as cm:
                    self.repo.call("GET", "labels")
                self.assertTrue(cm.exception.rate_limited)

    def test_a_server_error_is_tried_again(self):
        self._answers((502, {}, b""), (200, {}, [1]))
        self.assertEqual(self.repo.call("GET", "labels"), [1])

    def test_a_server_error_that_stays_is_raised(self):
        self._answers(*[(502, {}, b"")] * github_api.ATTEMPTS)
        with self.assertRaises(github_api.ApiError):
            self.repo.call("PATCH", "issues/comments/1", {"body": "x"})
        self.assertEqual(len(self.server.seen), github_api.ATTEMPTS)

    def test_a_post_is_not_repeated(self):
        """The first may have gone through: a second would comment twice."""
        self._answers((502, {}, b""))
        with self.assertRaises(github_api.ApiError):
            self.repo.call("POST", "issues/1/comments", {"body": "x"})
        self.assertEqual(len(self.server.seen), 1)

    def test_a_lost_connection_is_tried_again_then_raised(self):
        with (
            patch("urllib.request.urlopen", side_effect=OSError("gone")) as urlopen,
            self.assertRaisesRegex(OSError, "gone"),
        ):
            self.repo.call("GET", "labels")
        self.assertEqual(urlopen.call_count, github_api.ATTEMPTS)

    def test_every_try_is_a_new_request(self):
        """``urlopen`` changes a request sent through a proxy: used again, the
        third try would leave TLS and show the token."""
        with (
            patch("urllib.request.urlopen", side_effect=OSError("gone")) as urlopen,
            self.assertRaises(OSError),
        ):
            self.repo.call("GET", "labels")
        requests = {id(call.args[0]) for call in urlopen.call_args_list}
        self.assertEqual(len(requests), github_api.ATTEMPTS)

    def test_an_answer_that_breaks_off_is_tried_again(self):
        broken = http.client.IncompleteRead(b"[")
        with (
            patch("urllib.request.urlopen", side_effect=broken) as urlopen,
            self.assertRaises(http.client.IncompleteRead),
        ):
            self.repo.call("GET", "labels")
        self.assertEqual(urlopen.call_count, github_api.ATTEMPTS)

    def test_a_short_rate_limit_is_waited_out(self):
        self._answers((429, {"Retry-After": "7"}, b""), (201, {}, {"id": 1}))
        with patch("time.sleep") as sleep:
            got = self.repo.call("POST", "issues/1/comments", {"body": "x"})
        self.assertEqual(got, {"id": 1})
        sleep.assert_called_once_with(7)

    def test_a_long_or_second_rate_limit_is_raised(self):
        for waits in (["3600"], ["7", "7"]):
            with self.subTest(waits=waits):
                self.server.seen.clear()
                self._answers(*((403, {"Retry-After": w}, b"") for w in waits))
                with self.assertRaises(github_api.ApiError) as cm:
                    self.repo.call("GET", "labels")
                self.assertTrue(cm.exception.rate_limited)
                self.assertEqual(len(self.server.seen), len(waits))

    def test_a_redirect_does_not_get_the_token(self):
        self._answers((302, {"Location": f"{self.host}/elsewhere"}, b""), (200, {}, []))
        self.repo.call("GET", "labels")
        (_, _, first, _), (_, path, second, _) = self.server.seen
        self.assertIn("Authorization", first)
        self.assertEqual(path, "/elsewhere")
        self.assertNotIn("Authorization", second)


class TestTlsContext(unittest.TestCase):
    """A company's own authority, named the way pip reads it."""

    def _loaded(self, path):
        with (
            patch.dict(os.environ, {"REQUESTS_CA_BUNDLE": path}),
            patch.object(ssl.SSLContext, "load_verify_locations") as load,
            patch(
                "ssl.create_default_context",
                return_value=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            ),
        ):
            github_api._tls_context()
        return load.call_args_list

    def test_a_file_a_folder_and_none(self):
        with tempfile.NamedTemporaryFile() as bundle:
            [loaded] = self._loaded(bundle.name)
            self.assertEqual(loaded.kwargs, {"cafile": bundle.name, "capath": None})
        with tempfile.TemporaryDirectory() as folder:
            [loaded] = self._loaded(folder)
            self.assertEqual(loaded.kwargs, {"cafile": None, "capath": folder})
        self.assertEqual(self._loaded(""), [])

    def test_certificates_are_verified(self):
        tls = github_api._tls_context()
        self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(tls.check_hostname)
