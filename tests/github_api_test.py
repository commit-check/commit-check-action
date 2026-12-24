"""The REST calls, made for real against a server on this machine."""

import contextlib
import email.utils
import http.client
import io
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock, patch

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


#: Where every call goes out, for a test that answers none.
OPEN = "urllib.request.OpenerDirector.open"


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
        environ = patch.dict(os.environ, env)
        environ.start()
        self.addCleanup(environ.stop)
        sleep = patch("time.sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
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
        """A page can be short and still not be the last."""
        more = {
            "Link": '<https://api.github.com/x?page=2>; rel="next", <y>; rel="last"'
        }
        last = {"Link": '<https://api.github.com/x?page=1>; rel="prev"'}
        self._answers((200, more, [1, 2]), (200, last, [3]))
        self.assertEqual(self.repo.every("labels"), [1, 2, 3])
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
            ({"Retry-After": "60"}, "Forbidden"),
            ({}, "API rate limit exceeded"),
        ):
            with self.subTest(headers=headers, message=message):
                refused = (403, headers, {"message": message})
                self._answers(*[refused] * github_api.ATTEMPTS)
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

    def test_a_post_is_tried_again_with_its_payload(self):
        self._answers((502, {}, b""), (201, {}, {"id": 1}))
        got = self.repo.call("POST", "issues/1/comments", {"body": "x"})
        self.assertEqual(got, {"id": 1})
        sent = [(method, body) for method, _, _, body in self.server.seen]
        self.assertEqual(sent, [("POST", b'{"body": "x"}')] * 2)

    def test_a_refusal_is_not_tried_again(self):
        for status in (401, 403, 404, 422):
            with self.subTest(status=status):
                self.server.seen.clear()
                self._answers((status, {"X-RateLimit-Remaining": "0"}, b""))
                with self.assertRaises(github_api.ApiError):
                    self.repo.call("GET", "labels")
                self.assertEqual(len(self.server.seen), 1)

    def test_a_lost_connection_is_tried_again_then_raised(self):
        for lost in (OSError("gone"), http.client.IncompleteRead(b"[")):
            with (
                self.subTest(lost=lost),
                patch(OPEN, side_effect=lost) as opened,
                self.assertRaises(type(lost)),
            ):
                self.repo.call("GET", "labels")
            self.assertEqual(opened.call_count, github_api.ATTEMPTS)

    def test_every_try_is_a_new_request(self):
        """``urllib`` changes a request sent through a proxy."""
        with (
            patch(OPEN, side_effect=OSError("gone")) as opened,
            self.assertRaises(OSError),
        ):
            self.repo.call("GET", "labels")
        requests = {id(call.args[0]) for call in opened.call_args_list}
        self.assertEqual(len(requests), github_api.ATTEMPTS)

    def test_a_rate_limit_is_waited_out(self):
        now = int(time.time())
        primary = {"message": "API rate limit exceeded for installation."}
        for status, headers, body, wait in (
            (429, {"Retry-After": "7"}, b"", 7),
            (403, {"Retry-After": "0"}, b"", 1),
            (
                429,
                {"Retry-After": email.utils.formatdate(now + 7, usegmt=True)},
                b"",
                7,
            ),
            (
                503,
                {"Retry-After": email.utils.formatdate(now - 7, usegmt=True)},
                b"",
                1,
            ),
            (403, {"X-RateLimit-Reset": str(now + 900)}, primary, 901),
            (403, {"X-RateLimit-Reset": str(now - 5)}, primary, 1),
            (403, {}, primary, 1),
            (403, {}, {"message": "You have exceeded a secondary rate limit."}, 60),
            (403, {}, {"message": "An abuse detection mechanism."}, 60),
        ):
            with self.subTest(headers=headers, body=body):
                self.sleep.reset_mock()
                self._answers((status, headers, body), (201, {}, {"id": 1}))
                log = io.StringIO()
                with (
                    patch("time.time", return_value=now),
                    contextlib.redirect_stdout(log),
                ):
                    got = self.repo.call("POST", "issues/1/comments", {"body": "x"})
                self.assertEqual(got, {"id": 1})
                self.sleep.assert_called_once_with(wait)
                self.assertIn(f"waiting {wait} s", log.getvalue())

    def test_a_renamed_repository_is_followed(self):
        """The same call, with its payload and the token, at the new URL."""
        for status in (301, 307, 308):
            with self.subTest(status=status):
                self.server.seen.clear()
                moved = {"Location": f"{self.host}/repositories/7/issues/1/comments"}
                self._answers((status, moved, b""), (201, {}, {"id": 1}))
                got = self.repo.call("POST", "issues/1/comments", {"body": "x"})
                self.assertEqual(got, {"id": 1})
                method, path, headers, body = self.server.seen[1]
                self.assertEqual(method, "POST")
                self.assertEqual(path, "/repositories/7/issues/1/comments")
                self.assertEqual(headers["Authorization"], "Bearer token")
                self.assertEqual(body, b'{"body": "x"}')

    def test_the_token_goes_to_no_other_host(self):
        for location in ("http://localhost:1/x", "https://127.0.0.1/x"):
            with self.subTest(location=location):
                self.server.seen.clear()
                self._answers((301, {"Location": location}, b""))
                with self.assertRaises(github_api.ApiError) as cm:
                    self.repo.call("GET", "labels")
                self.assertEqual(cm.exception.status, 301)
                self.assertEqual(len(self.server.seen), 1)


class TestProxy(unittest.TestCase):
    """The proxy a runner's environment names, read as pip reads it."""

    def _proxy(self, url="https://api.github.com/x", **env):
        with patch.dict(os.environ, env, clear=True):
            return github_api._proxy(url)

    def test_a_proxy_without_a_port_gets_its_own(self):
        for named, used in (
            ("http://proxy.local", "http://proxy.local:80"),
            ("https://proxy.local", "https://proxy.local:443"),
            ("proxy.local:3128", "http://proxy.local:3128"),
            ("http://me:pw@proxy.local:8080", "http://me:pw@proxy.local:8080"),
            ("HTTPS://proxy.local:8443", "https://proxy.local:8443"),
        ):
            with self.subTest(named=named):
                self.assertEqual(self._proxy(HTTPS_PROXY=named), used)

    def test_no_proxy_named_is_none(self):
        # The system's settings can name one too, on macOS and Windows.
        with patch("urllib.request.getproxies", return_value={}):
            self.assertEqual(self._proxy(), "")

    def test_all_proxy_is_the_fallback(self):
        self.assertEqual(self._proxy(ALL_PROXY="http://all:1"), "http://all:1")
        got = self._proxy(ALL_PROXY="http://all:1", HTTPS_PROXY="http://own:2")
        self.assertEqual(got, "http://own:2")

    def test_no_proxy(self):
        ghes = "https://10.1.2.3/api/v3"
        for url, listed, proxied in (
            ("https://ghes.corp/api/v3", ".corp", False),
            ("https://ghes.corp:8443/api/v3", "ghes.corp:8443", False),
            ("https://ghes.corp:8443/api/v3", "ghes.corp:9443", True),
            (ghes, "x.corp, 10.0.0.0/8", False),
            (ghes, "192.168.0.0/16,nonsense/8", True),
            ("https://api.github.com", "10.0.0.0/8", True),
        ):
            with self.subTest(url=url, listed=listed):
                got = self._proxy(url, HTTPS_PROXY="http://p:1", NO_PROXY=listed)
                self.assertEqual(bool(got), proxied)

    def test_a_proxy_that_speaks_tls_gets_a_tls_connection(self):
        """And one that does not, or no tunnel at all, the usual one."""
        tls = ssl.create_default_context()
        for proxy, url, own in (
            ("https://proxy.local:443", "https://api.github.com/x", True),
            ("http://proxy.local:80", "https://api.github.com/x", False),
            ("https://proxy.local:443", "http://ghes.corp/x", False),
        ):
            with self.subTest(proxy=proxy, url=url):
                request = urllib.request.Request(url)
                request.set_proxy("proxy.local", "https")
                handler = github_api._Https(tls, proxy)
                with patch.object(handler, "do_open") as do_open:
                    handler.https_open(request)
                used = do_open.call_args.args[0]
                self.assertEqual(used is github_api._ConnectionThroughTlsProxy, own)

    def test_both_connections_through_a_tls_proxy_are_verified(self):
        tls = MagicMock()
        connection = github_api._ConnectionThroughTlsProxy(
            "proxy.local", context=tls, timeout=1
        )
        connection.set_tunnel("api.github.com")
        with (
            patch("socket.create_connection") as dial,
            patch.object(connection, "_tunnel"),
            patch.object(github_api, "_from_pip") as from_pip,
        ):
            connection.connect()
        from_pip.assert_called_once_with("urllib3.util.ssltransport")
        inner = from_pip().SSLTransport
        dial.assert_called_once_with(("proxy.local", 443), 1)
        outer = tls.wrap_socket
        outer.assert_called_once_with(dial(), server_hostname="proxy.local")
        inner.assert_called_once_with(outer(), tls, server_hostname="api.github.com")
        self.assertIs(connection.sock, inner())


class TestFromPip(unittest.TestCase):
    """What pip bundles, from the installed pip alone."""

    def test_what_the_action_uses_is_there(self):
        self.assertTrue(os.path.isfile(github_api._from_pip("certifi").where()))
        transport = github_api._from_pip("urllib3.util.ssltransport")
        self.assertTrue(callable(transport.SSLTransport))

    def test_a_pip_py_in_the_way_is_not_run(self):
        root = os.path.dirname(os.path.dirname(github_api.__file__))
        code = (
            f"import sys; sys.path[:0] = [sys.argv[1], {root!r}]\n"
            "from action import github_api\n"
            "print(github_api._from_pip('certifi').where())"
        )
        with tempfile.TemporaryDirectory() as planted:
            with open(os.path.join(planted, "pip.py"), "w", encoding="utf-8") as f:
                f.write("raise SystemExit('the planted pip.py ran')")
            ran = subprocess.run(
                [sys.executable, "-c", code, planted],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertTrue(ran.stdout.strip(), ran.stderr)

    def test_no_pip(self):
        with (
            patch("sysconfig.get_path", return_value="/nowhere"),
            self.assertRaises(ImportError),
        ):
            github_api._from_pip("certifi")


class TestTlsContext(unittest.TestCase):
    """The authorities a runner trusts, its company's own among them."""

    def _loaded(self, **env):
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(ssl.SSLContext, "load_verify_locations") as load,
            patch(
                "ssl.create_default_context",
                return_value=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
            ),
        ):
            github_api._tls_context()
        return [call.kwargs for call in load.call_args_list]

    def test_the_list_of_pip_is_read(self):
        """For a Python that comes without certificates."""
        bundled = github_api._from_pip("certifi").where()
        self.assertEqual(self._loaded(), [{"cafile": bundled}])

    def test_a_pip_without_a_list_is_no_error(self):
        with patch.object(github_api, "_from_pip", side_effect=ImportError):
            self.assertEqual(self._loaded(), [])

    def test_the_company_bundle_is_a_file_or_a_folder(self):
        with tempfile.NamedTemporaryFile() as bundle:
            for name in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
                loaded = self._loaded(**{name: bundle.name})[-1]
                self.assertEqual(loaded, {"cafile": bundle.name, "capath": None})
        with tempfile.TemporaryDirectory() as folder:
            loaded = self._loaded(REQUESTS_CA_BUNDLE=folder)[-1]
            self.assertEqual(loaded, {"cafile": None, "capath": folder})

    def test_certificates_are_verified(self):
        tls = github_api._tls_context()
        self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(tls.check_hostname)
