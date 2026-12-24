"""The few GitHub REST calls the action makes, on the standard library.

A client library would bring some ten packages from PyPI into a step that
holds the workflow's token; commit-check itself needs none.
"""

import email.utils
import http.client
import importlib.machinery
import importlib.util
import ipaddress
import json
import os
import socket
import ssl
import sys
import sysconfig
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

#: Seconds one call may take.
TIMEOUT = 15

#: How often a call is tried when GitHub does not answer it.
ATTEMPTS = 11

#: Seconds to wait when GitHub reports a secondary rate limit without saying
#: how long it lasts.
SECONDARY_LIMIT_WAIT = 60

#: The most items GitHub lists on one page.
PER_PAGE = 100


class ApiError(Exception):
    """GitHub refused a call: the HTTP status, and its own words if any."""

    def __init__(
        self, status: int, detail: str = "", rate_limited: bool = False
    ) -> None:
        super().__init__(f"HTTP {status}{f': {detail}' if detail else ''}")
        self.status = status
        self.detail = detail
        #: Too many calls. GitHub answers that with a 403 as well, so the
        #: status alone reads as a missing permission.
        self.rate_limited = rate_limited or "rate limit" in detail.lower()


def _from_pip(name: str) -> Any:
    """A module that pip bundles, from the pip installed beside this Python.

    A plain import would look in the directory of ``main.py`` first, and take
    a ``pip.py`` that lies there.

    :raises ImportError: If there is no pip, or it bundles no such module.
    """
    installed = [sysconfig.get_path("purelib")]
    spec = importlib.machinery.PathFinder.find_spec("pip", installed)
    if spec is None or spec.loader is None:
        raise ImportError("pip is not installed")
    if getattr(sys.modules.get("pip"), "__file__", None) != spec.origin:
        sys.modules["pip"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules["pip"])
    return importlib.import_module(f"pip._vendor.{name}")


def _tls_context() -> ssl.SSLContext:
    """The system's certificates, pip's, and a company's own.

    A Python can come without any (the installer from python.org on macOS
    does), so pip's list is read too: pip has just used it to install
    commit-check. A runner behind a company proxy or on GitHub Enterprise
    Server names its own authority in one of the two variables pip reads.
    """
    tls = ssl.create_default_context()
    try:
        tls.load_verify_locations(cafile=_from_pip("certifi").where())
    except (ImportError, OSError):
        pass  # The system's certificates are enough on most runners.
    extra = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
    if extra:
        folder = os.path.isdir(extra)
        tls.load_verify_locations(
            cafile=None if folder else extra, capath=extra if folder else None
        )
    return tls


def _in_no_proxy_network(host: str) -> bool:
    """Whether ``NO_PROXY`` names a network, as in ``10.0.0.0/8``, with *host*.

    ``urllib`` reads names and single addresses there, but no networks.
    """
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    for entry in urllib.request.getproxies().get("no", "").split(","):
        try:
            if "/" in entry and address in ipaddress.ip_network(entry.strip(), False):
                return True
        except ValueError:
            continue
    return False


def _proxy(url: str) -> str:
    """The proxy the environment names for *url*, with its port, or ``""``."""
    parts = urllib.parse.urlsplit(url)
    # An entry of NO_PROXY can name a port too, hence the whole address.
    if urllib.request.proxy_bypass(parts.netloc) or _in_no_proxy_network(
        parts.hostname or ""
    ):
        return ""
    proxies = urllib.request.getproxies()
    proxy = proxies.get(parts.scheme) or proxies.get("all") or ""
    if not proxy:
        return ""
    if "://" not in proxy:
        proxy = f"http://{proxy}"
    named = urllib.parse.urlsplit(proxy)
    address = named.netloc
    if named.port is None:
        # urllib would take the port of the URL it calls, not of the proxy.
        port = 443 if named.scheme == "https" else 80
        address = f"{address.rstrip(':')}:{port}"
    return f"{named.scheme}://{address}"


class _ConnectionThroughTlsProxy(http.client.HTTPSConnection):
    """A connection to GitHub through a proxy that itself speaks TLS.

    ``http.client`` talks to every proxy in plain text, and ``ssl`` cannot
    put one TLS connection inside another; the urllib3 in pip can.
    """

    def __init__(self, *args: Any, context: ssl.SSLContext, **kwargs: Any) -> None:
        super().__init__(*args, context=context, **kwargs)
        self._tls = context

    def set_tunnel(self, host: str, *args: Any, **kwargs: Any) -> None:
        super().set_tunnel(host, *args, **kwargs)
        self._target = urllib.parse.urlsplit(f"//{host}").hostname

    def connect(self) -> None:
        layered = _from_pip("urllib3.util.ssltransport").SSLTransport
        plain = socket.create_connection((self.host, self.port), self.timeout)
        self.sock = self._tls.wrap_socket(plain, server_hostname=self.host)
        self._tunnel()  # type: ignore[attr-defined]
        self.sock = layered(self.sock, self._tls, server_hostname=self._target)


class _Https(urllib.request.HTTPSHandler):
    """``https`` calls, also through a proxy that speaks TLS."""

    def __init__(self, tls: ssl.SSLContext, proxy: str) -> None:
        super().__init__(context=tls)
        self._tls = tls
        self._tls_proxy = proxy.startswith("https://")

    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        if self._tls_proxy and not req.has_proxy():  # In a tunnel, that is.
            return self.do_open(_ConnectionThroughTlsProxy, req, context=self._tls)  # type: ignore[arg-type]
        return super().https_open(req)


class _Moved(urllib.request.HTTPRedirectHandler):
    """Follow a repository that was renamed: the same call, at its new URL.

    ``urllib`` would repeat a ``POST`` as a ``GET``. A redirect to another
    host is refused, for the token must not go there.
    """

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        old, new = map(urllib.parse.urlsplit, (req.full_url, newurl))
        if code not in (301, 307, 308) or old[:2] != new[:2]:
            return None
        return _request(
            req.get_method(), newurl, req.data, req.unredirected_hdrs["Authorization"]
        )


def _request(
    method: str, url: str, data: Any, authorization: str
) -> urllib.request.Request:
    """The request for one try, never used for a second one: ``urllib``
    changes a request that goes through a proxy."""
    request = urllib.request.Request(
        url,
        data=data,
        headers={
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "commit-check-action",
        },
        method=method,
    )
    request.add_unredirected_header("Authorization", authorization)
    return request


def _refusal(error: urllib.error.HTTPError) -> ApiError:
    """The ``ApiError`` for an error response, with its ``message`` if any."""
    try:
        data = json.loads(error.read())
    except (OSError, ValueError, http.client.HTTPException):
        data = None
    detail = str(data.get("message") or "") if isinstance(data, dict) else ""
    return ApiError(error.code, detail, rate_limited="Retry-After" in error.headers)


def _seconds(retry_after: str) -> int | None:
    """The wait a ``Retry-After`` header asks for: seconds, or a date."""
    if retry_after.isdecimal():
        return int(retry_after)
    try:
        date = email.utils.parsedate_to_datetime(retry_after)
    except ValueError:
        return None
    return int(date.timestamp()) - int(time.time())


def _limit_wait(error: urllib.error.HTTPError, detail: str) -> int:
    """The seconds until a rate limit is over, 0 if *error* is not one."""
    asked = _seconds(error.headers.get("Retry-After") or "")
    if asked is not None and error.code in (403, 429, 503):
        return max(asked, 1)
    if error.code not in (403, 429):
        return 0
    said = detail.lower()
    if said.startswith("api rate limit exceeded"):
        reset = error.headers.get("X-RateLimit-Reset") or ""
        left = int(reset) - int(time.time()) if reset.isdecimal() else 0
        return max(left, 0) + 1
    if "secondary rate limit" in said or "abuse detection" in said:
        return SECONDARY_LIMIT_WAIT
    return 0


class Repository:
    """The REST API of one repository."""

    def __init__(self, token: str, name: str) -> None:
        api_url = os.getenv("GITHUB_API_URL") or "https://api.github.com"
        self.url = f"{api_url.rstrip('/')}/repos/{name}"
        self._token = token

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        """Make one call and return the decoded answer, ``None`` for an empty one.

        :raises ApiError: If GitHub answers with an error.
        :raises OSError: If it cannot be reached.
        :raises http.client.HTTPException: If the answer breaks off.
        """
        return self.exchange(method, path, payload)[0]

    def exchange(self, method: str, path: str, payload: Any = None) -> tuple[Any, str]:
        """Make one call; return the decoded answer and its ``Link`` header.

        A server error or a lost connection is tried again. So is a call over
        the rate limit, once the time GitHub names has passed. A comment whose
        first try did get through is then there twice; the next run deletes
        the older one.
        """
        url = f"{self.url}/{path}"
        data = None if payload is None else json.dumps(payload).encode()
        tls, proxy = _tls_context(), _proxy(url)
        proxies = {url.partition(":")[0]: proxy} if proxy else {}
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies), _Https(tls, proxy), _Moved()
        )
        attempt = 1
        while True:
            wait = 1
            request = _request(method, url, data, f"Bearer {self._token}")
            try:
                with opener.open(request, timeout=TIMEOUT) as response:
                    body = response.read()
                    link = response.headers.get("Link") or ""
                return (json.loads(body) if body else None), link
            except urllib.error.HTTPError as e:
                refusal = _refusal(e)
                limit = _limit_wait(e, refusal.detail)
                if attempt == ATTEMPTS or not (limit or e.code >= 500):
                    raise refusal from e
                if limit:
                    wait = limit
                    print(
                        f"GitHub's rate limit is reached: waiting {wait} s.", flush=True
                    )
            except (OSError, http.client.HTTPException):
                if attempt == ATTEMPTS:
                    raise
            time.sleep(wait)
            attempt += 1

    def every(self, path: str) -> list[Any]:
        """Every item of a list, all pages of it."""
        items: list[Any] = []
        page = 1
        while True:
            found, link = self.exchange(
                "GET", f"{path}?per_page={PER_PAGE}&page={page}"
            )
            items.extend(found)
            # A page can be short and still not be the last.
            if 'rel="next"' not in link:
                return items
            page += 1


def repository() -> Repository:
    """The repository the workflow runs for, with the step's token.

    :raises ValueError: If the environment lacks either.
    """
    token, name = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_REPOSITORY")
    if not token:
        raise ValueError("GITHUB_TOKEN is not set")
    if not name:
        raise ValueError("GITHUB_REPOSITORY is not set")
    return Repository(token, name)
