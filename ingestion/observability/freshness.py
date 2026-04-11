"""Data freshness monitoring for ingested Snowflake tables."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests

logger = logging.getLogger(__name__)


@dataclass
class FreshnessResult:
    """Outcome of a freshness check for a single endpoint's target table."""

    is_stale: bool
    last_ingested_at: datetime | None
    staleness_minutes: int
    endpoint_name: str
    threshold_minutes: int

    def __str__(self) -> str:
        state = "STALE" if self.is_stale else "FRESH"
        if self.last_ingested_at:
            return (
                f"{state}: {self.endpoint_name} last ingested "
                f"{self.last_ingested_at.isoformat()} "
                f"({self.staleness_minutes} min ago, threshold={self.threshold_minutes} min)"
            )
        return f"{state}: {self.endpoint_name} — no data found in target table"


class FreshnessMonitor:
    """Queries Snowflake to determine whether ingested data is sufficiently fresh.

    Usage::

        monitor = FreshnessMonitor()
        result = monitor.check_freshness(
            endpoint_name="stripe_customers",
            threshold_minutes=480,
            snowflake_conn=conn,
            database="RAW",
            schema="STRIPE",
            table="CUSTOMERS",
        )
        monitor.alert_if_stale(result, channel="#data-alerts")
    """

    def check_freshness(
        self,
        endpoint_name: str,
        threshold_minutes: int,
        snowflake_conn: Any,
        database: str = "RAW",
        schema: str = "PUBLIC",
        table: str | None = None,
    ) -> FreshnessResult:
        """Query ``MAX(_ingested_at)`` and compare against *threshold_minutes*.

        Args:
            endpoint_name: Used in result reporting and defaults for table name.
            threshold_minutes: Maximum acceptable staleness in minutes.
            snowflake_conn: An open Snowflake connection (or compatible cursor provider).
            database: Snowflake database name.
            schema: Snowflake schema name.
            table: Table name; defaults to the upper-cased endpoint_name.

        Returns:
            A :class:`FreshnessResult` describing the current freshness state.
        """
        target_table = table or endpoint_name.upper()
        fully_qualified = f"{database}.{schema}.{target_table}"
        sql = f"SELECT MAX(_ingested_at) FROM {fully_qualified}"  # noqa: S608

        try:
            with snowflake_conn.cursor() as cur:
                cur.execute(sql)
                row = cur.fetchone()
        except Exception as exc:
            logger.error(
                "Freshness query failed for %s: %s", fully_qualified, exc
            )
            return FreshnessResult(
                is_stale=True,
                last_ingested_at=None,
                staleness_minutes=-1,
                endpoint_name=endpoint_name,
                threshold_minutes=threshold_minutes,
            )

        if not row or row[0] is None:
            logger.warning("Freshness check: no rows found in %s", fully_qualified)
            return FreshnessResult(
                is_stale=True,
                last_ingested_at=None,
                staleness_minutes=-1,
                endpoint_name=endpoint_name,
                threshold_minutes=threshold_minutes,
            )

        last_ingested_at: datetime = row[0]
        if last_ingested_at.tzinfo is None:
            last_ingested_at = last_ingested_at.replace(tzinfo=timezone.utc)

        now = datetime.now(timezone.utc)
        staleness_minutes = int((now - last_ingested_at).total_seconds() / 60)
        is_stale = staleness_minutes > threshold_minutes

        result = FreshnessResult(
            is_stale=is_stale,
            last_ingested_at=last_ingested_at,
            staleness_minutes=staleness_minutes,
            endpoint_name=endpoint_name,
            threshold_minutes=threshold_minutes,
        )
        logger.info("Freshness check: %s", result)
        return result

    def alert_if_stale(
        self,
        freshness_result: FreshnessResult,
        channel: str = "#data-alerts",
        slack_webhook_url: str | None = None,
    ) -> None:
        """Send an alert when *freshness_result* indicates staleness.

        Always emits a ``logger.warning`` log. If *slack_webhook_url* is
        provided (or the ``SLACK_WEBHOOK_URL`` env var is set), posts a
        Slack message to *channel*.

        Args:
            freshness_result: The result from :meth:`check_freshness`.
            channel: Slack channel name for the alert (e.g. ``"#data-alerts"``).
            slack_webhook_url: Slack incoming webhook URL. Falls back to the
                ``SLACK_WEBHOOK_URL`` environment variable.
        """
        if not freshness_result.is_stale:
            return

        message = (
            f":warning: *Data Freshness Alert* — `{freshness_result.endpoint_name}`\n"
            f"Last ingested: {freshness_result.last_ingested_at or 'never'}\n"
            f"Staleness: {freshness_result.staleness_minutes} min "
            f"(threshold: {freshness_result.threshold_minutes} min)\n"
            f"Channel: {channel}"
        )

        logger.warning("STALE DATA ALERT: %s", freshness_result)

        webhook_url = slack_webhook_url or os.environ.get("SLACK_WEBHOOK_URL")
        if webhook_url:
            self._post_slack(webhook_url, channel, message)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _post_slack(webhook_url: str, channel: str, message: str) -> None:
        payload = {"channel": channel, "text": message}
        try:
            resp = requests.post(webhook_url, json=payload, timeout=10)
            resp.raise_for_status()
            logger.debug("Slack alert sent to %s", channel)
        except Exception as exc:
            logger.error("Failed to send Slack alert to %s: %s", channel, exc)
