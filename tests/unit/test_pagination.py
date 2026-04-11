"""Unit tests for pagination handlers."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from ingestion.pagination.pagination import (
    CursorPaginator,
    LinkHeaderPaginator,
    NoPaginator,
    OffsetLimitPaginator,
    PaginationFactory,
)


def _mock_response(json_data=None, headers=None, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = json_data or {}
    resp.headers = headers or {}
    return resp


class TestCursorPaginator:
    def test_has_next_when_has_more_is_true(self):
        paginator = CursorPaginator(
            cursor_param="starting_after",
            cursor_response_path="data[-1].id",
            has_more_response_path="has_more",
        )
        resp = _mock_response({"data": [{"id": "cus_123"}], "has_more": True})
        assert paginator.has_next_page(resp) is True

    def test_has_next_false_when_has_more_false(self):
        paginator = CursorPaginator(
            cursor_param="starting_after",
            cursor_response_path="data[-1].id",
            has_more_response_path="has_more",
        )
        resp = _mock_response({"data": [{"id": "cus_last"}], "has_more": False})
        assert paginator.has_next_page(resp) is False

    def test_next_params_extracts_cursor(self):
        paginator = CursorPaginator(
            cursor_param="starting_after",
            cursor_response_path="data[-1].id",
            has_more_response_path="has_more",
        )
        resp = _mock_response({"data": [{"id": "cus_abc"}, {"id": "cus_xyz"}], "has_more": True})
        paginator.has_next_page(resp)
        params = paginator.next_params(resp)
        assert params["starting_after"] == "cus_xyz"

    def test_fallback_to_cursor_path_when_no_has_more(self):
        paginator = CursorPaginator(
            cursor_param="cursor",
            cursor_response_path="meta.next_cursor",
        )
        resp = _mock_response({"meta": {"next_cursor": "tok_next"}})
        assert paginator.has_next_page(resp) is True

    def test_has_next_false_when_cursor_is_none(self):
        paginator = CursorPaginator(
            cursor_param="cursor",
            cursor_response_path="meta.next_cursor",
        )
        resp = _mock_response({"meta": {"next_cursor": None}})
        assert paginator.has_next_page(resp) is False

    def test_first_params_includes_per_page(self):
        paginator = CursorPaginator(
            cursor_param="cursor",
            cursor_response_path="next",
            per_page_param="limit",
            per_page_default=100,
        )
        params = paginator.first_params()
        assert params["limit"] == 100

    def test_invalid_cursor_path_returns_false(self):
        paginator = CursorPaginator(
            cursor_param="cursor",
            cursor_response_path="nonexistent.path",
        )
        resp = _mock_response({"data": []})
        assert paginator.has_next_page(resp) is False


class TestOffsetLimitPaginator:
    def test_has_next_when_full_page_returned(self):
        paginator = OffsetLimitPaginator(page_size=3)
        resp = _mock_response([{"id": i} for i in range(3)])
        assert paginator.has_next_page(resp) is True

    def test_has_next_false_when_partial_page(self):
        paginator = OffsetLimitPaginator(page_size=50)
        resp = _mock_response([{"id": 1}, {"id": 2}])
        assert paginator.has_next_page(resp) is False

    def test_has_next_false_when_empty_page(self):
        paginator = OffsetLimitPaginator(page_size=50)
        resp = _mock_response([])
        assert paginator.has_next_page(resp) is False

    def test_offset_increments_on_next_params(self):
        paginator = OffsetLimitPaginator(
            offset_param="offset", limit_param="limit", page_size=25
        )
        resp = _mock_response([{"id": i} for i in range(25)])
        paginator.has_next_page(resp)
        params = paginator.next_params(resp)
        assert params["offset"] == 25

    def test_page_increments_on_next_params(self):
        paginator = OffsetLimitPaginator(
            page_param="page", limit_param="per_page", page_size=10, start_page=1
        )
        resp = _mock_response([{"id": i} for i in range(10)])
        paginator.has_next_page(resp)
        params = paginator.next_params(resp)
        assert params["page"] == 2

    def test_counts_items_in_envelope(self):
        paginator = OffsetLimitPaginator(page_size=5)
        resp = _mock_response({"results": [{"id": i} for i in range(5)]})
        assert paginator.has_next_page(resp) is True

    def test_first_params_includes_limit_and_page(self):
        paginator = OffsetLimitPaginator(
            page_param="page", limit_param="limit", page_size=20, start_page=1
        )
        params = paginator.first_params()
        assert params["limit"] == 20
        assert params["page"] == 1


class TestLinkHeaderPaginator:
    def test_has_next_when_link_header_present(self):
        paginator = LinkHeaderPaginator()
        resp = _mock_response(
            headers={
                "Link": '<https://api.example.com/items?page=2>; rel="next", '
                        '<https://api.example.com/items?page=10>; rel="last"'
            }
        )
        assert paginator.has_next_page(resp) is True

    def test_has_next_false_when_no_next_rel(self):
        paginator = LinkHeaderPaginator()
        resp = _mock_response(
            headers={"Link": '<https://api.example.com/items?page=1>; rel="first"'}
        )
        assert paginator.has_next_page(resp) is False

    def test_has_next_false_when_no_link_header(self):
        paginator = LinkHeaderPaginator()
        resp = _mock_response(headers={})
        assert paginator.has_next_page(resp) is False

    def test_next_params_contains_next_url(self):
        paginator = LinkHeaderPaginator()
        resp = _mock_response(
            headers={"Link": '<https://api.example.com/items?page=3>; rel="next"'}
        )
        paginator.has_next_page(resp)
        params = paginator.next_params(resp)
        assert params["_next_url"] == "https://api.example.com/items?page=3"

    def test_next_url_property(self):
        paginator = LinkHeaderPaginator()
        resp = _mock_response(
            headers={"Link": '<https://api.example.com/page/5>; rel="next"'}
        )
        paginator.has_next_page(resp)
        assert paginator.next_url == "https://api.example.com/page/5"

    def test_first_params_includes_per_page(self):
        paginator = LinkHeaderPaginator(per_page_param="per_page", per_page_default=30)
        params = paginator.first_params()
        assert params["per_page"] == 30


class TestNoPaginator:
    def test_always_returns_false(self):
        paginator = NoPaginator()
        resp = _mock_response({"data": "plenty"})
        assert paginator.has_next_page(resp) is False

    def test_next_params_is_empty(self):
        paginator = NoPaginator()
        assert paginator.next_params(_mock_response()) == {}


class TestPaginationFactory:
    def test_none_strategy_returns_no_paginator(self):
        handler = PaginationFactory.create({"strategy": "none"})
        assert isinstance(handler, NoPaginator)

    def test_cursor_strategy(self):
        handler = PaginationFactory.create(
            {
                "strategy": "cursor",
                "cursor_param": "after",
                "cursor_response_path": "meta.cursor",
            }
        )
        assert isinstance(handler, CursorPaginator)

    def test_offset_limit_strategy(self):
        handler = PaginationFactory.create(
            {"strategy": "offset_limit", "per_page_default": 50}
        )
        assert isinstance(handler, OffsetLimitPaginator)

    def test_link_header_strategy(self):
        handler = PaginationFactory.create({"strategy": "link_header"})
        assert isinstance(handler, LinkHeaderPaginator)

    def test_unknown_strategy_raises(self):
        with pytest.raises(ValueError, match="Unknown pagination strategy"):
            PaginationFactory.create({"strategy": "scroll"})

    def test_default_strategy_is_none(self):
        handler = PaginationFactory.create({})
        assert isinstance(handler, NoPaginator)
