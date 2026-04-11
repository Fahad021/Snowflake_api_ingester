"""Structured pipeline logger backed by structlog with optional Snowflake persistence."""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

try:
    import structlog

    _structlog_available = True
except ImportError:
    _structlog_available = False

_std_logger = logging.getLogger(__name__)


def _get_logger(name: str) -> Any:
    if _structlog_available:
        return structlog.get_logger(name)
    return _std_logger


class PipelineLogger:
    """Structured logger for ingestion pipeline events.

    Writes log events with consistent fields to both the configured logging
    backend (structlog when available, stdlib otherwise) and optionally to a
    Snowflake table (``RAW.PIPELINE.RUNS``) for audit / dashboarding.

    Standard log fields
    -------------------
    pipeline_name : str
        Logical name for the pipeline (e.g. "stripe_customers").
    endpoint : str
        API endpoint identifier.
    batch_id : str
        UUID for the current ingestion batch.
    run_id : str
        Unique run identifier (UUID) set at construction time.
    duration_seconds : float
        Wall-clock seconds for the completed run.
    records_processed : int
        Number of records successfully written downstream.
    status : str
        "running" | "success" | "failed".

    Usage::

        logger = PipelineLogger(pipeline_name="stripe_customers", snowflake_writer=writer)
        run_id = logger.log_start(endpoint="stripe_customers")
        # ... run pipeline ...
        logger.log_success(run_id=run_id, records_processed=500, duration_seconds=12.4)
    """

    _RUNS_TABLE = "RAW.PIPELINE.RUNS"

    def __init__(
        self,
        pipeline_name: str,
        snowflake_writer: Any | None = None,
    ) -> None:
        self.pipeline_name = pipeline_name
        self._writer = snowflake_writer
        self._log = _get_logger(__name__)

    # ------------------------------------------------------------------
    # Public logging methods
    # ------------------------------------------------------------------

    def log_start(self, endpoint: str, run_id: str | None = None) -> str:
        """Log the start of a pipeline run.

        Returns:
            The run_id (generated if not provided).
        """
        run_id = run_id or str(uuid.uuid4())
        self._emit(
            event="pipeline_start",
            level="info",
            pipeline_name=self.pipeline_name,
            endpoint=endpoint,
            run_id=run_id,
            status="running",
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        self._write_to_snowflake(
            run_id=run_id,
            endpoint=endpoint,
            status="running",
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        return run_id

    def log_success(
        self,
        run_id: str,
        endpoint: str,
        records_processed: int,
        duration_seconds: float,
        pages_fetched: int = 0,
        batch_id: str | None = None,
    ) -> None:
        """Log a successful pipeline completion."""
        self._emit(
            event="pipeline_success",
            level="info",
            pipeline_name=self.pipeline_name,
            endpoint=endpoint,
            run_id=run_id,
            batch_id=batch_id or run_id,
            status="success",
            records_processed=records_processed,
            pages_fetched=pages_fetched,
            duration_seconds=round(duration_seconds, 3),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
        self._write_to_snowflake(
            run_id=run_id,
            endpoint=endpoint,
            status="success",
            rows_ingested=records_processed,
            pages_fetched=pages_fetched,
            duration_seconds=round(duration_seconds, 3),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )

    def log_failure(
        self,
        run_id: str,
        endpoint: str,
        error: Exception,
        duration_seconds: float,
        records_processed: int = 0,
        batch_id: str | None = None,
    ) -> None:
        """Log a failed pipeline run."""
        self._emit(
            event="pipeline_failure",
            level="error",
            pipeline_name=self.pipeline_name,
            endpoint=endpoint,
            run_id=run_id,
            batch_id=batch_id or run_id,
            status="failed",
            records_processed=records_processed,
            duration_seconds=round(duration_seconds, 3),
            error_type=type(error).__name__,
            error_message=str(error),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )
        self._write_to_snowflake(
            run_id=run_id,
            endpoint=endpoint,
            status="failed",
            rows_ingested=records_processed,
            duration_seconds=round(duration_seconds, 3),
            error_message=str(error),
            completed_at=datetime.now(timezone.utc).isoformat(),
        )

    def log_schema_drift(
        self,
        run_id: str,
        endpoint: str,
        drift_summary: str,
        action_taken: str,
    ) -> None:
        """Log a schema drift detection event."""
        self._emit(
            event="schema_drift_detected",
            level="warning",
            pipeline_name=self.pipeline_name,
            endpoint=endpoint,
            run_id=run_id,
            drift_summary=drift_summary,
            action_taken=action_taken,
            detected_at=datetime.now(timezone.utc).isoformat(),
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _emit(self, event: str, level: str, **fields: Any) -> None:
        """Dispatch to structlog or stdlib depending on availability."""
        if _structlog_available:
            bound = self._log.bind(**fields)
            getattr(bound, level)(event)
        else:
            msg = f"{event} " + " ".join(f"{k}={v}" for k, v in fields.items())
            getattr(_std_logger, level)(msg)

    def _write_to_snowflake(self, run_id: str, endpoint: str, **kwargs: Any) -> None:
        """Upsert a run record to ``RAW.PIPELINE.RUNS``; swallows all errors."""
        if self._writer is None:
            return
        try:
            row: dict[str, Any] = {
                "RUN_ID": run_id,
                "ENDPOINT_NAME": endpoint,
                "PIPELINE_NAME": self.pipeline_name,
                **{k.upper(): v for k, v in kwargs.items()},
            }
            self._writer.upsert_pipeline_run(self._RUNS_TABLE, row)
        except Exception as exc:
            _std_logger.warning(
                "PipelineLogger failed to write to Snowflake: %s", exc
            )
