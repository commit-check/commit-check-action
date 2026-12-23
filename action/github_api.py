"""The few GitHub REST calls the action makes, on the standard library.

A client library would bring some ten packages from PyPI into a step that
holds the workflow's token; commit-check itself needs none.
"""

import http.client
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

#: Seconds one call may take.
TIMEOUT = 15

#: How often a call that can be repeated is tried when GitHub does not answer.
ATTEMPTS = 3

#: The longest wait GitHub may ask for, in seconds, that is worth it.
MAX_WAIT = 60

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


def _tls_context() -> ssl.SSLContext:
    """The system's certificates, and those ``REQUESTS_CA_BUNDLE`` names.

    A runner behind a company proxy or on GitHub Enterprise Server names its
    own authority there; pip reads the same variable.
    """
    tls = ssl.create_default_context()
    extra = os.getenv("REQUESTS_CA_BUNDLE")
    if extra:
        folder = os.path.isdir(extra)
        tls.load_verify_locations(
            cafile=None if folder else extra, capath=extra if folder else None
        )
    return tls


def _refusal(error: urllib.error.HTTPError) -> ApiError:
    """The ``ApiError`` for an error response, with its ``message`` if any."""
    try:
        data = json.loads(error.read())
    except (OSError, ValueError, http.client.HTTPException):
        data = None
    detail = str(data.get("message") or "") if isinstance(data, dict) else ""
    headers = error.headers
    limited = "Retry-After" in headers or headers.get("X-RateLimit-Remaining") == "0"
    return ApiError(error.code, detail, rate_limited=limited)


def _asked_wait(error: urllib.error.HTTPError) -> int:
    """The seconds a rate limit asks to wait, 0 if it does not say or is long."""
    asked = error.headers.get("Retry-After") or ""
    if error.code not in (403, 429) or not asked.isdecimal():
        return 0
    return int(asked) if int(asked) <= MAX_WAIT else 0


class Repository:
    """The REST API of one repository."""

    def __init__(self, token: str, name: str) -> None:
        api_url = os.getenv("GITHUB_API_URL") or "https://api.github.com"
        self.url = f"{api_url.rstrip('/')}/repos/{name}"
        self._token = token

    def call(self, method: str, path: str, payload: Any = None) -> Any:
        """Make one call and return the decoded answer, ``None`` for an empty one.

        A server error or a lost connection is tried again, but not for a
        ``POST``: the first one may have gone through, and a second would
        post the comment twice. A rate limit that asks for a short wait
        refused the call, so any method is tried again after it.

        :raises ApiError: If GitHub answers with an error.
        :raises OSError: If it cannot be reached.
        :raises http.client.HTTPException: If the answer breaks off.
        """
        attempts = 1 if method == "POST" else ATTEMPTS
        waited = False
        attempt = 1
        while True:
            try:
                with urllib.request.urlopen(
                    self._request(method, path, payload),
                    timeout=TIMEOUT,
                    context=_tls_context(),
                ) as response:
                    body = response.read()
                return json.loads(body) if body else None
            except urllib.error.HTTPError as e:
                wait = _asked_wait(e)
                if wait and not waited:
                    waited = True
                    time.sleep(wait)
                    continue
                if e.code < 500 or attempt == attempts:
                    raise _refusal(e) from e
            except (OSError, http.client.HTTPException):
                if attempt == attempts:
                    raise
            time.sleep(attempt)
            attempt += 1

    def _request(self, method: str, path: str, payload: Any) -> urllib.request.Request:
        """The request for one try, never used for a second one.

        ``urlopen`` changes a request that goes through a proxy: sent again,
        it would leave the encrypted connection, with the token in it.
        """
        request = urllib.request.Request(
            f"{self.url}/{path}",
            data=None if payload is None else json.dumps(payload).encode(),
            headers={
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "commit-check-action",
            },
            method=method,
        )
        # Not sent on to wherever a redirect points.
        request.add_unredirected_header("Authorization", f"Bearer {self._token}")
        return request

    def every(self, path: str) -> list[Any]:
        """Every item of a list, all pages of it."""
        items: list[Any] = []
        page = 1
        while True:
            found = self.call("GET", f"{path}?per_page={PER_PAGE}&page={page}")
            items.extend(found)
            if len(found) < PER_PAGE:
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
