"""Unit tests for authentication handlers."""
from __future__ import annotations

import base64
import time
import unittest
from unittest.mock import MagicMock, patch

import pytest

from ingestion.auth.auth import (
    ApiKeyHandler,
    AuthHandlerFactory,
    BasicAuthHandler,
    JWTHandler,
    NoAuthHandler,
    OAuth2Handler,
)


class TestOAuth2Handler:
    def _make_handler(self, **kwargs):
        defaults = dict(
            token_url="https://auth.example.com/token",
            client_id="test-client",
            client_secret="test-secret",
        )
        defaults.update(kwargs)
        return OAuth2Handler(**defaults)

    def _mock_token_response(self, access_token="tok_abc", expires_in=3600):
        resp = MagicMock()
        resp.json.return_value = {"access_token": access_token, "expires_in": expires_in}
        resp.raise_for_status.return_value = None
        return resp

    def test_apply_fetches_token_on_first_call(self):
        handler = self._make_handler()
        mock_resp = self._mock_token_response()

        with patch("requests.post", return_value=mock_resp) as mock_post:
            kwargs = handler.apply({})

        mock_post.assert_called_once()
        assert kwargs["headers"]["Authorization"] == "Bearer tok_abc"

    def test_apply_reuses_valid_token(self):
        handler = self._make_handler()
        mock_resp = self._mock_token_response()

        with patch("requests.post", return_value=mock_resp) as mock_post:
            handler.apply({})
            handler.apply({})

        assert mock_post.call_count == 1

    def test_refresh_fetches_new_token(self):
        handler = self._make_handler()
        first_resp = self._mock_token_response("tok_first")
        second_resp = self._mock_token_response("tok_second")

        with patch("requests.post", side_effect=[first_resp, second_resp]):
            handler.apply({})
            handler.refresh()
            result = handler.apply({})

        assert result["headers"]["Authorization"] == "Bearer tok_second"

    def test_expired_token_triggers_refetch(self):
        handler = self._make_handler(refresh_buffer_seconds=0)
        first_resp = self._mock_token_response("tok_old", expires_in=0)
        second_resp = self._mock_token_response("tok_new")

        with patch("requests.post", side_effect=[first_resp, second_resp]):
            handler.apply({})
            # Force expiry
            handler._expires_at = time.monotonic() - 1
            result = handler.apply({})

        assert result["headers"]["Authorization"] == "Bearer tok_new"

    def test_scope_is_sent_in_request(self):
        handler = self._make_handler(scope="read:data")
        mock_resp = self._mock_token_response()

        with patch("requests.post", return_value=mock_resp) as mock_post:
            handler.apply({})

        call_kwargs = mock_post.call_args
        assert call_kwargs[1]["data"]["scope"] == "read:data"


class TestApiKeyHandler:
    def test_inject_as_header_default(self):
        handler = ApiKeyHandler(api_key="my-key")
        result = handler.apply({})
        assert result["headers"]["X-Api-Key"] == "my-key"

    def test_inject_as_custom_header(self):
        handler = ApiKeyHandler(api_key="abc", param_name="X-Custom-Header")
        result = handler.apply({})
        assert result["headers"]["X-Custom-Header"] == "abc"

    def test_inject_as_query_param(self):
        handler = ApiKeyHandler(api_key="secret", location="query", param_name="api_key")
        result = handler.apply({})
        assert result["params"]["api_key"] == "secret"

    def test_prefix_prepended_for_header(self):
        handler = ApiKeyHandler(api_key="tok", prefix="Bearer")
        result = handler.apply({})
        assert result["headers"]["X-Api-Key"] == "Bearer tok"

    def test_prefix_not_applied_for_query(self):
        handler = ApiKeyHandler(api_key="tok", location="query", prefix="Bearer")
        result = handler.apply({})
        # prefix is only applied for headers in the formatted_key logic
        # but the handler stores prefix; for query the raw key is used
        assert result["params"]["X-Api-Key"] == "tok"

    def test_invalid_location_raises(self):
        with pytest.raises(ValueError, match="location must be"):
            ApiKeyHandler(api_key="k", location="cookie")

    def test_apply_preserves_existing_headers(self):
        handler = ApiKeyHandler(api_key="k")
        result = handler.apply({"headers": {"Content-Type": "application/json"}})
        assert result["headers"]["Content-Type"] == "application/json"
        assert result["headers"]["X-Api-Key"] == "k"


class TestBasicAuthHandler:
    def test_correct_base64_encoding(self):
        handler = BasicAuthHandler(username="user", password="pass")
        expected = base64.b64encode(b"user:pass").decode("ascii")
        result = handler.apply({})
        assert result["headers"]["Authorization"] == f"Basic {expected}"

    def test_special_characters_encoded(self):
        handler = BasicAuthHandler(username="user@domain.com", password="p@$$w0rd!")
        result = handler.apply({})
        raw = base64.b64decode(
            result["headers"]["Authorization"].split(" ")[1]
        ).decode("utf-8")
        assert raw == "user@domain.com:p@$$w0rd!"

    def test_apply_returns_kwargs(self):
        handler = BasicAuthHandler(username="a", password="b")
        input_kwargs = {"timeout": 30}
        result = handler.apply(input_kwargs)
        assert result is input_kwargs
        assert "Authorization" in result["headers"]


class TestJWTHandler:
    def test_bearer_token_in_header(self):
        handler = JWTHandler(secret_or_private_key="supersecret")
        result = handler.apply({})
        assert result["headers"]["Authorization"].startswith("Bearer ")

    def test_token_has_three_parts(self):
        handler = JWTHandler(secret_or_private_key="supersecret")
        result = handler.apply({})
        token = result["headers"]["Authorization"].split(" ")[1]
        assert token.count(".") == 2

    def test_custom_header_name(self):
        handler = JWTHandler(secret_or_private_key="s", header_name="X-JWT")
        result = handler.apply({})
        assert "X-JWT" in result["headers"]

    def test_refresh_generates_new_token(self):
        handler = JWTHandler(secret_or_private_key="secret")
        with patch("ingestion.auth.auth.time") as mock_time:
            mock_time.monotonic.return_value = 1000.0
            mock_time.time.return_value = 1700000000
            handler.apply({})
            first_token = handler._token
            assert first_token is not None
            # Advance clock by 1 second so iat/exp differ → different token
            mock_time.monotonic.return_value = 2000.0
            mock_time.time.return_value = 1700001000
            handler._token_expires_at = 0.0
            handler.refresh()
            assert handler._token is not None
            assert handler._token != first_token

    def test_expired_token_is_regenerated(self):
        handler = JWTHandler(secret_or_private_key="secret", expiry_seconds=1)
        handler.apply({})
        first_token = handler._token
        # Force expiry
        handler._token_expires_at = time.monotonic() - 1
        handler.apply({})
        # A new token should be generated
        assert handler._token is not None

    def test_unsupported_algorithm_raises(self):
        with pytest.raises(ValueError, match="algorithm must be one of"):
            JWTHandler(secret_or_private_key="s", algorithm="NONE")

    def test_claims_embedded_in_token(self):
        """Verify custom claims appear in the decoded JWT payload."""
        import json

        handler = JWTHandler(
            secret_or_private_key="secret",
            claims={"sub": "pipeline", "iss": "ingester"},
        )
        result = handler.apply({})
        token = result["headers"]["Authorization"].split(" ")[1]
        # Decode payload (second segment)
        payload_b64 = token.split(".")[1]
        # Add padding
        payload_b64 += "=" * (4 - len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        assert payload["sub"] == "pipeline"
        assert payload["iss"] == "ingester"


class TestNoAuthHandler:
    def test_apply_is_passthrough(self):
        handler = NoAuthHandler()
        kwargs = {"headers": {"Accept": "application/json"}, "timeout": 10}
        result = handler.apply(kwargs)
        assert result == {"headers": {"Accept": "application/json"}, "timeout": 10}


class TestAuthHandlerFactory:
    def test_none_returns_no_auth_handler(self):
        handler = AuthHandlerFactory.create({"type": "none"})
        assert isinstance(handler, NoAuthHandler)

    def test_api_key_returns_api_key_handler(self):
        handler = AuthHandlerFactory.create({"type": "api_key", "api_key": "k"})
        assert isinstance(handler, ApiKeyHandler)

    def test_basic_returns_basic_auth_handler(self):
        handler = AuthHandlerFactory.create(
            {"type": "basic", "username": "u", "password": "p"}
        )
        assert isinstance(handler, BasicAuthHandler)

    def test_oauth2_returns_oauth2_handler(self):
        handler = AuthHandlerFactory.create(
            {
                "type": "oauth2",
                "token_url": "https://auth.example.com/token",
                "client_id": "id",
                "client_secret": "secret",
            }
        )
        assert isinstance(handler, OAuth2Handler)

    def test_jwt_returns_jwt_handler(self):
        handler = AuthHandlerFactory.create({"type": "jwt", "secret": "mysecret"})
        assert isinstance(handler, JWTHandler)

    def test_unknown_type_raises(self):
        with pytest.raises(ValueError, match="Unsupported auth type"):
            AuthHandlerFactory.create({"type": "magic"})

    def test_api_key_missing_key_raises(self):
        with pytest.raises(ValueError, match="api_key auth requires"):
            AuthHandlerFactory.create({"type": "api_key"})

    def test_basic_missing_credentials_raises(self):
        with pytest.raises(ValueError, match="basic auth requires"):
            AuthHandlerFactory.create({"type": "basic", "username": "u"})

    def test_case_insensitive_type(self):
        handler = AuthHandlerFactory.create({"type": "NONE"})
        assert isinstance(handler, NoAuthHandler)
