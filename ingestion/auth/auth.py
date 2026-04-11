from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urlencode

import requests

logger = logging.getLogger(__name__)


class AuthHandler(ABC):
    """Abstract base class for all authentication handlers."""

    @abstractmethod
    def apply(self, request_kwargs: dict[str, Any]) -> dict[str, Any]:
        """Apply authentication to a requests call kwargs dict.

        Mutates and returns ``request_kwargs`` with auth credentials injected
        into headers, params, or auth tuple as appropriate.
        """

    def refresh(self) -> None:
        """Refresh credentials if they are expirable. No-op by default."""


# ---------------------------------------------------------------------------
# OAuth2 — client_credentials grant
# ---------------------------------------------------------------------------

class OAuth2Handler(AuthHandler):
    """Fetches and refreshes a Bearer token via the OAuth2 client_credentials grant."""

    def __init__(
        self,
        token_url: str,
        client_id: str,
        client_secret: str,
        scope: str | None = None,
        extra_params: dict[str, str] | None = None,
        refresh_buffer_seconds: int = 60,
    ) -> None:
        self._token_url = token_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._scope = scope
        self._extra_params = extra_params or {}
        self._refresh_buffer = refresh_buffer_seconds

        self._access_token: str | None = None
        self._expires_at: float = 0.0

    # ------------------------------------------------------------------
    def _fetch_token(self) -> None:
        payload: dict[str, str] = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        if self._scope:
            payload["scope"] = self._scope
        payload.update(self._extra_params)

        resp = requests.post(self._token_url, data=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()

        self._access_token = data["access_token"]
        expires_in = int(data.get("expires_in", 3600))
        self._expires_at = time.monotonic() + expires_in
        logger.debug("OAuth2 token fetched; expires in %ds", expires_in)

    def _is_expired(self) -> bool:
        return time.monotonic() >= (self._expires_at - self._refresh_buffer)

    def refresh(self) -> None:
        self._fetch_token()

    def apply(self, request_kwargs: dict[str, Any]) -> dict[str, Any]:
        if self._access_token is None or self._is_expired():
            self._fetch_token()
        headers = request_kwargs.setdefault("headers", {})
        headers["Authorization"] = f"Bearer {self._access_token}"
        return request_kwargs


# ---------------------------------------------------------------------------
# API Key
# ---------------------------------------------------------------------------

class ApiKeyHandler(AuthHandler):
    """Injects an API key into a request header or query parameter."""

    LOCATION_HEADER = "header"
    LOCATION_QUERY = "query"

    def __init__(
        self,
        api_key: str,
        location: str = "header",
        param_name: str = "X-Api-Key",
        prefix: str | None = None,
    ) -> None:
        if location not in (self.LOCATION_HEADER, self.LOCATION_QUERY):
            raise ValueError(f"location must be 'header' or 'query', got {location!r}")
        self._api_key = api_key
        self._location = location
        self._param_name = param_name
        self._prefix = prefix

    def _formatted_key(self) -> str:
        if self._prefix:
            return f"{self._prefix} {self._api_key}"
        return self._api_key

    def apply(self, request_kwargs: dict[str, Any]) -> dict[str, Any]:
        if self._location == self.LOCATION_HEADER:
            headers = request_kwargs.setdefault("headers", {})
            headers[self._param_name] = self._formatted_key()
        else:
            params = request_kwargs.setdefault("params", {})
            params[self._param_name] = self._api_key
        return request_kwargs


# ---------------------------------------------------------------------------
# Basic Auth
# ---------------------------------------------------------------------------

class BasicAuthHandler(AuthHandler):
    """Encodes username:password as a Base64 Authorization header."""

    def __init__(self, username: str, password: str) -> None:
        self._username = username
        self._password = password
        self._encoded = base64.b64encode(
            f"{username}:{password}".encode("utf-8")
        ).decode("ascii")

    def apply(self, request_kwargs: dict[str, Any]) -> dict[str, Any]:
        headers = request_kwargs.setdefault("headers", {})
        headers["Authorization"] = f"Basic {self._encoded}"
        return request_kwargs


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------

class JWTHandler(AuthHandler):
    """Creates and signs a JWT, then injects it as a Bearer token.

    Supports HS256 (HMAC-SHA256) and RS256 (RSA-SHA256) algorithms.
    Requires PyJWT to be installed; falls back to a manual HS256 implementation
    if PyJWT is not available.
    """

    _SUPPORTED_ALGORITHMS = ("HS256", "RS256")

    def __init__(
        self,
        secret_or_private_key: str | bytes,
        algorithm: str = "HS256",
        claims: dict[str, Any] | None = None,
        expiry_seconds: int = 3600,
        header_name: str = "Authorization",
    ) -> None:
        if algorithm not in self._SUPPORTED_ALGORITHMS:
            raise ValueError(
                f"algorithm must be one of {self._SUPPORTED_ALGORITHMS}, got {algorithm!r}"
            )
        self._key = secret_or_private_key
        self._algorithm = algorithm
        self._base_claims = claims or {}
        self._expiry_seconds = expiry_seconds
        self._header_name = header_name

        self._token: str | None = None
        self._token_expires_at: float = 0.0

    # ------------------------------------------------------------------

    @staticmethod
    def _b64url_encode(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")

    def _build_token_hs256(self) -> str:
        now = int(time.time())
        payload = {**self._base_claims, "iat": now, "exp": now + self._expiry_seconds}
        header = {"alg": "HS256", "typ": "JWT"}

        header_enc = self._b64url_encode(
            json.dumps(header, separators=(",", ":")).encode()
        )
        payload_enc = self._b64url_encode(
            json.dumps(payload, separators=(",", ":")).encode()
        )
        signing_input = f"{header_enc}.{payload_enc}".encode("ascii")

        key = (
            self._key.encode("utf-8")
            if isinstance(self._key, str)
            else self._key
        )
        sig = hmac.new(key, signing_input, hashlib.sha256).digest()
        return f"{header_enc}.{payload_enc}.{self._b64url_encode(sig)}"

    def _generate_token(self) -> str:
        try:
            import jwt  # PyJWT

            now = int(time.time())
            payload = {
                **self._base_claims,
                "iat": now,
                "exp": now + self._expiry_seconds,
            }
            return jwt.encode(payload, self._key, algorithm=self._algorithm)
        except ImportError:
            if self._algorithm != "HS256":
                raise RuntimeError(
                    "PyJWT is required for RS256. Install with: pip install PyJWT"
                )
            return self._build_token_hs256()

    def _is_expired(self) -> bool:
        return time.monotonic() >= self._token_expires_at - 30

    def refresh(self) -> None:
        self._token = self._generate_token()
        self._token_expires_at = time.monotonic() + self._expiry_seconds

    def apply(self, request_kwargs: dict[str, Any]) -> dict[str, Any]:
        if self._token is None or self._is_expired():
            self.refresh()
        headers = request_kwargs.setdefault("headers", {})
        headers[self._header_name] = f"Bearer {self._token}"
        return request_kwargs


# ---------------------------------------------------------------------------
# No-op handler
# ---------------------------------------------------------------------------

class NoAuthHandler(AuthHandler):
    """Pass-through handler for public endpoints that require no authentication."""

    def apply(self, request_kwargs: dict[str, Any]) -> dict[str, Any]:
        return request_kwargs


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

class AuthHandlerFactory:
    """Creates the appropriate AuthHandler from a contract auth config dict."""

    @staticmethod
    def create(config: dict[str, Any]) -> AuthHandler:
        """Instantiate an AuthHandler from an endpoint contract auth section.

        Expected keys vary by type:
        - ``type``: one of ``api_key``, ``basic``, ``oauth2``, ``jwt``, ``none``
        - Additional keys depend on the auth type (see docstrings above).

        Environment variables are supported for secrets via ``python-dotenv``
        conventions — callers should load ``.env`` before calling this.
        """
        import os

        auth_type = config.get("type", "none").lower()

        if auth_type == "none":
            return NoAuthHandler()

        if auth_type == "api_key":
            key = config.get("api_key") or os.environ.get(
                config.get("secret_manager_key", "").replace("/", "_").upper(), ""
            )
            if not key:
                raise ValueError(
                    "api_key auth requires 'api_key' in config or a matching env var"
                )
            return ApiKeyHandler(
                api_key=key,
                location=config.get("location", "header"),
                param_name=config.get("header", "X-Api-Key"),
                prefix=config.get("prefix"),
            )

        if auth_type == "basic":
            username = config.get("username") or os.environ.get("BASIC_AUTH_USERNAME", "")
            password = config.get("password") or os.environ.get("BASIC_AUTH_PASSWORD", "")
            if not username or not password:
                raise ValueError(
                    "basic auth requires 'username' and 'password' in config or env vars"
                )
            return BasicAuthHandler(username=username, password=password)

        if auth_type == "oauth2":
            return OAuth2Handler(
                token_url=config["token_url"],
                client_id=config.get("client_id")
                or os.environ.get("OAUTH2_CLIENT_ID", ""),
                client_secret=config.get("client_secret")
                or os.environ.get("OAUTH2_CLIENT_SECRET", ""),
                scope=config.get("scope"),
                extra_params=config.get("extra_params", {}),
                refresh_buffer_seconds=int(config.get("refresh_buffer_seconds", 60)),
            )

        if auth_type == "jwt":
            key = config.get("secret") or os.environ.get("JWT_SECRET", "")
            if not key:
                raise ValueError(
                    "jwt auth requires 'secret' in config or JWT_SECRET env var"
                )
            return JWTHandler(
                secret_or_private_key=key,
                algorithm=config.get("algorithm", "HS256"),
                claims=config.get("claims", {}),
                expiry_seconds=int(config.get("expiry_seconds", 3600)),
            )

        raise ValueError(f"Unsupported auth type: {auth_type!r}")
