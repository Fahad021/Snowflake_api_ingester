from __future__ import annotations

import re
from abc import ABC, abstractmethod
from functools import reduce
from typing import Any

import requests


def _get_nested(data: Any, dotted_path: str) -> Any:
    """Navigate a nested dict/list using a dotted path with optional list index.

    Examples::

        _get_nested({"a": {"b": 1}}, "a.b")      -> 1
        _get_nested({"data": [{"id": "xyz"}]}, "data[-1].id")  -> "xyz"
    """
    parts = dotted_path.split(".")
    current = data
    for part in parts:
        # Support list indexing: field[-1] or field[0]
        match = re.fullmatch(r"(\w+)\[(-?\d+)\]", part)
        if match:
            key, idx = match.group(1), int(match.group(2))
            if isinstance(current, dict):
                current = current[key]
            current = current[idx]
        elif isinstance(current, dict):
            current = current[part]
        elif isinstance(current, list):
            current = [item[part] for item in current if isinstance(item, dict)]
        else:
            raise KeyError(f"Cannot navigate path segment {part!r} on {type(current)}")
    return current


class PaginationHandler(ABC):
    """Abstract base for all pagination strategies."""

    @abstractmethod
    def has_next_page(self, response: requests.Response) -> bool:
        """Return True if there is another page of results to fetch."""

    @abstractmethod
    def next_params(self, response: requests.Response) -> dict[str, Any]:
        """Return the query-parameter dict needed to fetch the next page."""

    def first_params(self) -> dict[str, Any]:
        """Return query parameters for the very first request."""
        return {}


# ---------------------------------------------------------------------------
# Cursor-based pagination
# ---------------------------------------------------------------------------

class CursorPaginator(PaginationHandler):
    """Reads a cursor value from the JSON response body to fetch the next page.

    Supports:
    - ``has_more_response_path``: dotted path to a boolean "has_more" field.
    - ``cursor_response_path``: dotted path to the value used as the next cursor.
    - ``cursor_param``: query-param name sent to the API.
    - ``per_page_param`` / ``per_page_default``: optional page-size param.
    """

    def __init__(
        self,
        cursor_param: str,
        cursor_response_path: str,
        has_more_response_path: str | None = None,
        per_page_param: str | None = None,
        per_page_default: int | None = None,
    ) -> None:
        self._cursor_param = cursor_param
        self._cursor_response_path = cursor_response_path
        self._has_more_path = has_more_response_path
        self._per_page_param = per_page_param
        self._per_page_default = per_page_default
        self._next_cursor: str | None = None

    def first_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self._per_page_param and self._per_page_default:
            params[self._per_page_param] = self._per_page_default
        return params

    def has_next_page(self, response: requests.Response) -> bool:
        try:
            data = response.json()
        except Exception:
            return False

        if self._has_more_path:
            try:
                has_more = _get_nested(data, self._has_more_path)
                return bool(has_more)
            except (KeyError, IndexError, TypeError):
                return False

        # Fallback: check whether cursor path resolves to a value.
        try:
            cursor = _get_nested(data, self._cursor_response_path)
            return cursor is not None
        except (KeyError, IndexError, TypeError):
            return False

    def next_params(self, response: requests.Response) -> dict[str, Any]:
        data = response.json()
        cursor = _get_nested(data, self._cursor_response_path)
        self._next_cursor = cursor
        params: dict[str, Any] = {self._cursor_param: cursor}
        if self._per_page_param and self._per_page_default:
            params[self._per_page_param] = self._per_page_default
        return params


# ---------------------------------------------------------------------------
# Offset/limit pagination
# ---------------------------------------------------------------------------

class OffsetLimitPaginator(PaginationHandler):
    """Increments an offset by page_size; stops when fewer results are returned."""

    def __init__(
        self,
        page_param: str | None = None,
        limit_param: str | None = None,
        offset_param: str | None = None,
        page_size: int = 50,
        start_page: int = 1,
        start_offset: int = 0,
    ) -> None:
        self._page_param = page_param
        self._limit_param = limit_param
        self._offset_param = offset_param
        self._page_size = page_size
        self._current_page = start_page
        self._current_offset = start_offset
        self._last_count: int | None = None

    def first_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self._limit_param:
            params[self._limit_param] = self._page_size
        if self._page_param:
            params[self._page_param] = self._current_page
        if self._offset_param:
            params[self._offset_param] = self._current_offset
        return params

    def _count_records(self, response: requests.Response) -> int:
        try:
            data = response.json()
            if isinstance(data, list):
                return len(data)
            if isinstance(data, dict):
                # Common envelope keys
                for key in ("data", "results", "items", "records"):
                    if key in data and isinstance(data[key], list):
                        return len(data[key])
            return 0
        except Exception:
            return 0

    def has_next_page(self, response: requests.Response) -> bool:
        count = self._count_records(response)
        self._last_count = count
        return count >= self._page_size

    def next_params(self, response: requests.Response) -> dict[str, Any]:
        self._current_page += 1
        self._current_offset += self._page_size

        params: dict[str, Any] = {}
        if self._limit_param:
            params[self._limit_param] = self._page_size
        if self._page_param:
            params[self._page_param] = self._current_page
        if self._offset_param:
            params[self._offset_param] = self._current_offset
        return params


# ---------------------------------------------------------------------------
# Link-header pagination (RFC 5988)
# ---------------------------------------------------------------------------

_LINK_PATTERN = re.compile(r'<([^>]+)>;\s*rel="([^"]+)"')


def _parse_link_header(header_value: str) -> dict[str, str]:
    """Parse a ``Link:`` header into a ``{rel: url}`` mapping."""
    links: dict[str, str] = {}
    for url, rel in _LINK_PATTERN.findall(header_value):
        links[rel] = url
    return links


class LinkHeaderPaginator(PaginationHandler):
    """Follows the ``Link: <url>; rel="next"`` RFC 5988 header pattern."""

    def __init__(
        self,
        per_page_param: str | None = None,
        per_page_default: int | None = None,
    ) -> None:
        self._per_page_param = per_page_param
        self._per_page_default = per_page_default
        self._next_url: str | None = None

    def first_params(self) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if self._per_page_param and self._per_page_default:
            params[self._per_page_param] = self._per_page_default
        return params

    def has_next_page(self, response: requests.Response) -> bool:
        link_header = response.headers.get("Link", "")
        links = _parse_link_header(link_header)
        self._next_url = links.get("next")
        return self._next_url is not None

    def next_params(self, response: requests.Response) -> dict[str, Any]:
        """Return the full next URL as a special ``_next_url`` key.

        Callers that understand this convention can replace the request URL
        entirely; others will receive an empty dict.
        """
        return {"_next_url": self._next_url} if self._next_url else {}

    @property
    def next_url(self) -> str | None:
        return self._next_url


# ---------------------------------------------------------------------------
# No-op paginator (single-page endpoints)
# ---------------------------------------------------------------------------

class NoPaginator(PaginationHandler):
    """Used for endpoints that return all data in a single response."""

    def has_next_page(self, response: requests.Response) -> bool:
        return False

    def next_params(self, response: requests.Response) -> dict[str, Any]:
        return {}


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

class PaginationFactory:
    """Creates a :class:`PaginationHandler` from a contract pagination section."""

    @staticmethod
    def create(config: dict[str, Any]) -> PaginationHandler:
        strategy = config.get("strategy", "none").lower()

        if strategy == "none":
            return NoPaginator()

        if strategy == "cursor":
            return CursorPaginator(
                cursor_param=config["cursor_param"],
                cursor_response_path=config["cursor_response_path"],
                has_more_response_path=config.get("has_more_response_path"),
                per_page_param=config.get("per_page_param"),
                per_page_default=config.get("per_page_default"),
            )

        if strategy == "offset_limit":
            return OffsetLimitPaginator(
                page_param=config.get("page_param"),
                limit_param=config.get("limit_param"),
                offset_param=config.get("offset_param"),
                page_size=int(config.get("per_page_default", 50)),
            )

        if strategy == "link_header":
            return LinkHeaderPaginator(
                per_page_param=config.get("per_page_param"),
                per_page_default=config.get("per_page_default"),
            )

        raise ValueError(f"Unknown pagination strategy: {strategy!r}")
