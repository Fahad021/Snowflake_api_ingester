"""Airflow sensor that validates API data freshness via Snowflake."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

try:
    from airflow.sensors.base import BaseSensorOperator
    from airflow.utils.decorators import apply_defaults
    _AIRFLOW_AVAILABLE = True
except ImportError:  # pragma: no cover — Airflow is an optional runtime dep
    # Provide a stub so the module can be imported without Airflow installed.
    class BaseSensorOperator:  # type: ignore[no-redef]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

    def apply_defaults(func: Any) -> Any:  # type: ignore[misc]
        return func

    _AIRFLOW_AVAILABLE = False


class ApiFreshnessSensor(BaseSensorOperator):
    """Poking sensor that verifies the target Snowflake table has been loaded recently.

    The sensor queries ``MAX(_ingested_at)`` from the endpoint's target table
    and returns ``True`` only when data is fresher than *threshold_minutes*.

    Example usage in a DAG::

        freshness_check = ApiFreshnessSensor(
            task_id="check_freshness",
            endpoint_name="stripe_customers",
            database="RAW",
            schema="STRIPE",
            table="CUSTOMERS",
            threshold_minutes=480,
            snowflake_conn_id="snowflake_default",
            poke_interval=300,
            timeout=3600,
        )
    """

    ui_color = "#e8f4fc"

    @apply_defaults
    def __init__(
        self,
        endpoint_name: str,
        database: str,
        schema: str,
        table: str,
        threshold_minutes: int = 60,
        snowflake_conn_id: str = "snowflake_default",
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.endpoint_name = endpoint_name
        self.database = database
        self.schema = schema
        self.table = table
        self.threshold_minutes = threshold_minutes
        self.snowflake_conn_id = snowflake_conn_id

    def poke(self, context: dict[str, Any]) -> bool:
        """Return True if the target table has data ingested within the threshold.

        Uses the Airflow SnowflakeHook when available, falling back to the
        project's own :class:`~ingestion.snowflake.writer.SnowflakeWriter` via
        ``SnowflakeWriter.from_env()`` in non-Airflow environments.
        """
        conn = self._get_snowflake_connection()
        try:
            return self._is_fresh(conn)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _get_snowflake_connection(self) -> Any:
        if _AIRFLOW_AVAILABLE:
            try:
                from airflow.providers.snowflake.hooks.snowflake import SnowflakeHook  # noqa: PLC0415
                hook = SnowflakeHook(snowflake_conn_id=self.snowflake_conn_id)
                return hook.get_conn()
            except ImportError:
                logger.warning(
                    "apache-airflow-providers-snowflake not installed; "
                    "falling back to SnowflakeWriter.from_env()"
                )

        from ingestion.snowflake.writer import SnowflakeWriter  # noqa: PLC0415
        writer = SnowflakeWriter.from_env()
        return writer._conn

    def _is_fresh(self, conn: Any) -> bool:
        fully_qualified = f"{self.database}.{self.schema}.{self.table}"
        sql = f"SELECT MAX(_ingested_at) FROM {fully_qualified}"  # noqa: S608

        with conn.cursor() as cur:
            cur.execute(sql)
            row = cur.fetchone()

        if not row or row[0] is None:
            logger.info(
                "Freshness check for %s.%s.%s: no rows found — not fresh",
                self.database,
                self.schema,
                self.table,
            )
            return False

        max_ingested_at: datetime = row[0]
        if max_ingested_at.tzinfo is None:
            max_ingested_at = max_ingested_at.replace(tzinfo=timezone.utc)

        now = datetime.now(timezone.utc)
        staleness_minutes = (now - max_ingested_at).total_seconds() / 60.0

        is_fresh = staleness_minutes <= self.threshold_minutes
        logger.info(
            "Freshness check for %s (endpoint=%s): last_ingested=%s "
            "staleness=%.1f min threshold=%d min fresh=%s",
            fully_qualified,
            self.endpoint_name,
            max_ingested_at.isoformat(),
            staleness_minutes,
            self.threshold_minutes,
            is_fresh,
        )
        return is_fresh
