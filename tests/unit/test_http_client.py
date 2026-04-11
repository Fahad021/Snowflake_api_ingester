"""Unit tests for HttpClient."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import pytest
import responses as responses_lib
from requests.exceptions import ConnectionError, HTTPError, Timeout

from ingestion.client.http_client import HttpClient


def _make_client(base_url="https://api.example.com", max_retries=3, **kwargs):
    return HttpClient(base_url=base_url, max_retries=max_retries, **kwargs)


class TestHttpClientGet:
    @responses_lib.activate
    def test_successful_get_returns_response(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/users",
            json={"data": [{"id": 1}]},
            status=200,
        )
        client = _make_client()
        resp = client.get("/users")
        assert resp.status_code == 200
        assert resp.json()["data"][0]["id"] == 1

    @responses_lib.activate
    def test_get_with_query_params(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/users",
            json={"data": []},
            status=200,
        )
        client = _make_client()
        client.get("/users", params={"page": 2, "limit": 50})
        assert "page=2" in responses_lib.calls[0].request.url

    @responses_lib.activate
    def test_get_with_custom_headers(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/data",
            json={},
            status=200,
        )
        client = _make_client()
        client.get("/data", headers={"X-Custom": "value"})
        assert responses_lib.calls[0].request.headers.get("X-Custom") == "value"

    @responses_lib.activate
    def test_404_raises_http_error(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/missing",
            json={"error": "not found"},
            status=404,
        )
        client = _make_client(max_retries=1)
        with pytest.raises(HTTPError):
            client.get("/missing")


class TestHttpClientRetry:
    @responses_lib.activate
    def test_retries_on_500_then_succeeds(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/flaky",
            json={"error": "server error"},
            status=500,
        )
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/flaky",
            json={"data": "ok"},
            status=200,
        )
        client = _make_client(max_retries=3)
        resp = client.get("/flaky")
        assert resp.status_code == 200

    @responses_lib.activate
    def test_exhausts_retries_on_persistent_500(self):
        for _ in range(5):
            responses_lib.add(
                responses_lib.GET,
                "https://api.example.com/broken",
                json={"error": "internal"},
                status=500,
            )
        client = _make_client(max_retries=3)
        with pytest.raises(HTTPError):
            client.get("/broken")

    @responses_lib.activate
    def test_retry_after_header_respected_on_429(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/rate-limited",
            json={},
            status=429,
            headers={"Retry-After": "0"},
        )
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/rate-limited",
            json={"data": "ok"},
            status=200,
        )
        client = _make_client(max_retries=3)
        resp = client.get("/rate-limited")
        assert resp.status_code == 200
        # Both the 429 and the 200 calls were made
        assert len(responses_lib.calls) >= 2

    @responses_lib.activate
    def test_429_without_retry_after_defaults_to_short_sleep(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/rate-limited2",
            json={},
            status=429,
            headers={},
        )
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/rate-limited2",
            json={"ok": True},
            status=200,
        )
        with patch("time.sleep"):
            client = _make_client(max_retries=3)
            resp = client.get("/rate-limited2")
        assert resp.status_code == 200


class TestHttpClientTimeout:
    def test_timeout_raises_after_exhausting_retries(self):
        with patch("requests.Session.request", side_effect=Timeout("timed out")):
            client = _make_client(max_retries=2)
            with pytest.raises(Timeout):
                client.get("/slow")

    def test_connection_error_retried(self):
        succeed_response = MagicMock()
        succeed_response.status_code = 200
        succeed_response.raise_for_status.return_value = None
        succeed_response.elapsed.total_seconds.return_value = 0.1

        with patch(
            "requests.Session.request",
            side_effect=[ConnectionError("network error"), succeed_response],
        ):
            client = _make_client(max_retries=3)
            resp = client.get("/unreliable")
        assert resp.status_code == 200


class TestHttpClientContextManager:
    @responses_lib.activate
    def test_context_manager_closes_session(self):
        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/data",
            json={},
            status=200,
        )
        with _make_client() as client:
            client.get("/data")
        # Session should be closed; accessing it shouldn't raise but requests
        # will be invalid — this just verifies __exit__ was called without error.

    @responses_lib.activate
    def test_auth_handler_applied_to_request(self):
        from ingestion.auth.auth import ApiKeyHandler

        responses_lib.add(
            responses_lib.GET,
            "https://api.example.com/secure",
            json={"ok": True},
            status=200,
        )
        handler = ApiKeyHandler(api_key="my-secret-key")
        client = _make_client(auth_handler=handler)
        client.get("/secure")
        assert (
            responses_lib.calls[0].request.headers.get("X-Api-Key") == "my-secret-key"
        )
