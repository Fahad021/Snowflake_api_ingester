from __future__ import annotations

import logging
import time
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)
from urllib3.util.retry import Retry

from ingestion.auth.auth import AuthHandler, NoAuthHandler

logger = logging.getLogger(__name__)

_DEFAULT_RETRY_ON_STATUS = frozenset([429, 500, 502, 503, 504])
_DEFAULT_TIMEOUT = 30
_DEFAULT_MAX_RETRIES = 5
_DEFAULT_BACKOFF_FACTOR = 1.0


def _is_retryable(exc: BaseException) -> bool:
    """Return True for transient network/HTTP errors that warrant a retry."""
    if isinstance(exc, requests.exceptions.Timeout):
        return True
    if isinstance(exc, requests.exceptions.ConnectionError):
        return True
    if isinstance(exc, requests.exceptions.HTTPError):
        status = exc.response.status_code if exc.response is not None else 0
        return status in _DEFAULT_RETRY_ON_STATUS
    return False


class HttpClient:
    """Thin, production-hardened wrapper around :class:`requests.Session`.

    Features:
    - Pluggable :class:`~ingestion.auth.auth.AuthHandler` for all auth schemes.
    - Automatic retry with exponential back-off via *tenacity*.
    - Respects ``Retry-After`` headers on 429 responses.
    - Connection pooling through a persistent :class:`requests.Session`.
    - Structured request/response logging.
    """

    def __init__(
        self,
        base_url: str,
        auth_handler: AuthHandler | None = None,
        timeout: int = _DEFAULT_TIMEOUT,
        max_retries: int = _DEFAULT_MAX_RETRIES,
        backoff_factor: float = _DEFAULT_BACKOFF_FACTOR,
        retry_on_status: frozenset[int] | set[int] | None = None,
        default_headers: dict[str, str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._auth_handler: AuthHandler = auth_handler or NoAuthHandler()
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff_factor = backoff_factor
        self._retry_on_status: frozenset[int] = (
            frozenset(retry_on_status) if retry_on_status else _DEFAULT_RETRY_ON_STATUS
        )
        self._default_headers: dict[str, str] = default_headers or {}

        self._session = self._build_session()

    # ------------------------------------------------------------------
    # Session setup
    # ------------------------------------------------------------------

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        # urllib3-level retry handles connection-level failures and status codes
        # while tenacity handles the higher-level retry logic.
        urllib3_retry = Retry(
            total=self._max_retries,
            backoff_factor=self._backoff_factor,
            status_forcelist=list(self._retry_on_status),
            allowed_methods=frozenset(["GET", "POST", "PUT", "PATCH", "DELETE"]),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=urllib3_retry, pool_maxsize=10)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        if self._default_headers:
            session.headers.update(self._default_headers)
        return session

    # ------------------------------------------------------------------
    # Internal request dispatcher
    # ------------------------------------------------------------------

    def _make_request(
        self,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> requests.Response:
        url = f"{self._base_url}/{path.lstrip('/')}" if path else self._base_url
        kwargs.setdefault("timeout", self._timeout)
        kwargs = self._auth_handler.apply(kwargs)

        logger.debug("HTTP %s %s params=%s", method.upper(), url, kwargs.get("params"))

        @retry(
            retry=retry_if_exception(_is_retryable),
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait_exponential(
                multiplier=self._backoff_factor, min=1, max=60
            ),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )
        def _execute() -> requests.Response:
            resp = self._session.request(method, url, **kwargs)
            if resp.status_code == 429:
                self._handle_rate_limit(resp)
                resp.raise_for_status()
            if resp.status_code in self._retry_on_status:
                resp.raise_for_status()
            resp.raise_for_status()
            return resp

        response = _execute()
        logger.debug(
            "HTTP %s %s -> %d (%.2fms)",
            method.upper(),
            url,
            response.status_code,
            response.elapsed.total_seconds() * 1000,
        )
        return response

    def _handle_rate_limit(self, response: requests.Response) -> None:
        """Block the current thread for the duration specified by Retry-After."""
        retry_after_raw = response.headers.get("Retry-After", "")
        try:
            wait = float(retry_after_raw) if retry_after_raw else 5.0
        except ValueError:
            # Retry-After can also be an HTTP date; default to 5 s for simplicity.
            wait = 5.0
        logger.warning("Rate limited (429). Sleeping %.1fs before retry.", wait)
        time.sleep(wait)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(
        self,
        path: str = "",
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        kwargs: dict[str, Any] = {}
        if params:
            kwargs["params"] = params
        if headers:
            kwargs["headers"] = headers
        return self._make_request("GET", path, **kwargs)

    def post(
        self,
        path: str = "",
        data: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        kwargs: dict[str, Any] = {}
        if data is not None:
            kwargs["data"] = data
        if json is not None:
            kwargs["json"] = json
        if headers:
            kwargs["headers"] = headers
        return self._make_request("POST", path, **kwargs)

    def put(
        self,
        path: str = "",
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        kwargs: dict[str, Any] = {}
        if json is not None:
            kwargs["json"] = json
        if headers:
            kwargs["headers"] = headers
        return self._make_request("PUT", path, **kwargs)

    def patch(
        self,
        path: str = "",
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        kwargs: dict[str, Any] = {}
        if json is not None:
            kwargs["json"] = json
        if headers:
            kwargs["headers"] = headers
        return self._make_request("PATCH", path, **kwargs)

    def delete(
        self,
        path: str = "",
        headers: dict[str, str] | None = None,
    ) -> requests.Response:
        kwargs: dict[str, Any] = {}
        if headers:
            kwargs["headers"] = headers
        return self._make_request("DELETE", path, **kwargs)

    # ------------------------------------------------------------------
    # Context-manager support
    # ------------------------------------------------------------------

    def close(self) -> None:
        self._session.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
