from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

try:
    import structlog as _structlog
    logger = _structlog.get_logger(__name__)
except ImportError:  # pragma: no cover
    logger = logging.getLogger(__name__)  # type: ignore[assignment]

from ingestion.auth.auth import AuthHandlerFactory
from ingestion.client.http_client import HttpClient
from ingestion.pagination.pagination import PaginationFactory, LinkHeaderPaginator
from ingestion.pipeline.dlq import DeadLetterQueue
from ingestion.schema.drift import SchemaDriftDetector, SchemaDriftError
from ingestion.snowflake.writer import SnowflakeWriter


class IngestionPipeline:
    """Orchestrates an end-to-end REST API → Snowflake ingestion run.

    High-level flow::

        pipeline = IngestionPipeline(config_path="docs/contracts/stripe_customers.yaml")
        pipeline.run()

    The pipeline:
    1. Loads and validates the YAML contract.
    2. Constructs auth handler, HTTP client, paginator, schema drift detector.
    3. Iterates pages, extracting records from each response.
    4. Validates each batch for schema drift.
    5. Writes passing records to Snowflake; pushes failing records to the DLQ.
    6. Updates the watermark for incremental strategies.
    7. Logs structured completion metrics.
    """

    def __init__(
        self,
        config_path: str | Path,
        snowflake_writer: SnowflakeWriter | None = None,
        dlq: DeadLetterQueue | None = None,
        dry_run: bool = False,
    ) -> None:
        self._config_path = Path(config_path)
        self._config = self._load_config(self._config_path)
        self._dry_run = dry_run

        endpoint_cfg = self._config["endpoint"]
        self._endpoint_name: str = endpoint_cfg["name"]
        self._base_url: str = endpoint_cfg["url"]
        self._method: str = endpoint_cfg.get("method", "GET").upper()

        auth_cfg = self._config.get("auth", {"type": "none"})
        pagination_cfg = self._config.get("pagination", {"strategy": "none"})
        rate_cfg = self._config.get("rate_limits", {})
        self._schema_cfg = self._config.get("schema", {})
        self._target_cfg = self._config.get("snowflake_target", {})
        self._ingestion_strategy = self._config.get("ingestion_strategy", {})
        self._drift_cfg = self._config.get("schema_drift", {})
        self._sla_cfg = self._config.get("sla", {})

        self._auth_handler = AuthHandlerFactory.create(auth_cfg)
        self._paginator = PaginationFactory.create(pagination_cfg)
        self._max_pages: int | None = pagination_cfg.get("max_pages")

        self._http_client = HttpClient(
            base_url=self._base_url,
            auth_handler=self._auth_handler,
            timeout=30,
            max_retries=int(rate_cfg.get("max_retries", 5)),
            retry_on_status=set(rate_cfg.get("retry_on_status", [429, 500, 502, 503, 504])),
        )

        self._drift_detector = SchemaDriftDetector(
            expected_fields=self._schema_cfg.get("fields", []),
        )

        self._writer = snowflake_writer
        self._dlq = dlq

        # Stats
        self._rows_ingested = 0
        self._pages_fetched = 0
        self._batch_id = str(uuid.uuid4())

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self) -> dict[str, Any]:
        """Execute the full ingestion pipeline.

        Returns:
            A metrics dict with keys: ``batch_id``, ``rows_ingested``,
            ``pages_fetched``, ``status``, ``duration_seconds``.
        """
        started_at = datetime.now(timezone.utc)
        log = logger.bind(
            endpoint=self._endpoint_name,
            batch_id=self._batch_id,
            strategy=self._ingestion_strategy.get("type", "full_refresh"),
        )
        log.info("pipeline_start")

        run_record: dict[str, Any] = {
            "RUN_ID": self._batch_id,
            "ENDPOINT_NAME": self._endpoint_name,
            "STARTED_AT": started_at.isoformat(),
            "STATUS": "running",
            "ROWS_INGESTED": 0,
            "PAGES_FETCHED": 0,
            "BATCH_ID": self._batch_id,
        }
        if self._writer:
            try:
                self._writer.upsert_pipeline_run("RAW.PIPELINE.RUNS", run_record)
            except Exception as exc:
                log.warning("pipeline_run_record_failed", error=str(exc))

        status = "success"
        error_message: str | None = None
        watermark: Any = None

        try:
            watermark = self._get_watermark()
            watermark = self._run_pages(watermark, log)
        except Exception as exc:
            status = "failed"
            error_message = str(exc)
            log.error("pipeline_failed", error=str(exc), exc_info=True)
            raise
        finally:
            completed_at = datetime.now(timezone.utc)
            duration = (completed_at - started_at).total_seconds()

            log.info(
                "pipeline_complete",
                status=status,
                rows_ingested=self._rows_ingested,
                pages_fetched=self._pages_fetched,
                duration_seconds=round(duration, 2),
            )

            if self._writer:
                final_run = {
                    **run_record,
                    "COMPLETED_AT": completed_at.isoformat(),
                    "STATUS": status,
                    "ROWS_INGESTED": self._rows_ingested,
                    "PAGES_FETCHED": self._pages_fetched,
                    "MAX_WATERMARK": str(watermark) if watermark else None,
                    "ERROR_MESSAGE": error_message,
                }
                try:
                    self._writer.upsert_pipeline_run("RAW.PIPELINE.RUNS", final_run)
                except Exception as exc:
                    log.warning("pipeline_run_update_failed", error=str(exc))

        return {
            "batch_id": self._batch_id,
            "rows_ingested": self._rows_ingested,
            "pages_fetched": self._pages_fetched,
            "status": status,
            "duration_seconds": round(
                (datetime.now(timezone.utc) - started_at).total_seconds(), 2
            ),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _run_pages(self, watermark: Any, log: Any) -> Any:
        """Fetch all pages and write each batch to Snowflake."""
        root_path = self._schema_cfg.get("root_path")
        drift_action = self._drift_cfg.get("action", "warn_and_continue")
        drift_enabled = self._drift_cfg.get("enabled", True)

        params = self._paginator.first_params()
        if watermark is not None:
            wm_col = self._ingestion_strategy.get("watermark_column")
            if wm_col:
                params[wm_col] = watermark

        page_num = 0
        max_watermark = watermark

        while True:
            if self._max_pages and page_num >= self._max_pages:
                log.info("max_pages_reached", page=page_num)
                break

            # LinkHeaderPaginator can return a full URL override
            next_url_override: str | None = None
            if isinstance(self._paginator, LinkHeaderPaginator) and page_num > 0:
                next_url_override = self._paginator.next_url

            response = self._http_client.get(
                path="" if next_url_override is None else next_url_override,
                params=params if next_url_override is None else None,
            )
            self._pages_fetched += 1
            page_num += 1

            records = self._extract_records(response.json(), root_path)
            log.debug("page_fetched", page=page_num, record_count=len(records))

            if not records:
                log.info("empty_page_stop", page=page_num)
                break

            # Schema drift check
            if drift_enabled and records:
                drift_report = self._drift_detector.check_batch(records)
                try:
                    self._drift_detector.handle(drift_report, drift_action)
                except SchemaDriftError:
                    if self._dlq:
                        for r in records:
                            self._dlq.put(
                                record=r,
                                error=SchemaDriftError(drift_report),
                                context={"page": page_num, "batch_id": self._batch_id},
                                batch_id=self._batch_id,
                            )
                    raise

            # Write to Snowflake
            if not self._dry_run and self._writer:
                try:
                    rows = self._writer.write_batch(
                        records=records,
                        target_config=self._target_cfg,
                        batch_id=self._batch_id,
                        source_endpoint=self._endpoint_name,
                    )
                    self._rows_ingested += rows
                except Exception as exc:
                    log.error("write_batch_failed", page=page_num, error=str(exc))
                    if self._dlq:
                        for r in records:
                            self._dlq.put(
                                record=r,
                                error=exc,
                                context={"page": page_num, "batch_id": self._batch_id},
                                batch_id=self._batch_id,
                            )
            elif self._dry_run:
                self._rows_ingested += len(records)

            # Track watermark for incremental loads
            wm_col = self._ingestion_strategy.get("watermark_column")
            if wm_col:
                for rec in records:
                    val = rec.get(wm_col)
                    if val is not None:
                        if max_watermark is None or val > max_watermark:
                            max_watermark = val

            if not self._paginator.has_next_page(response):
                break

            params = self._paginator.next_params(response)

        return max_watermark

    def _get_watermark(self) -> Any:
        strategy_type = self._ingestion_strategy.get("type", "full_refresh")
        if strategy_type != "incremental":
            return None
        if not self._writer:
            return None
        wm_col = self._ingestion_strategy.get("watermark_column")
        if not wm_col:
            return None
        try:
            return self._writer.get_watermark("RAW.PIPELINE.RUNS", self._endpoint_name)
        except Exception as exc:
            logger.warning("watermark_fetch_failed", error=str(exc))
            return None

    @staticmethod
    def _load_config(config_path: Path) -> dict[str, Any]:
        """Load and do a basic structural validation of the YAML contract."""
        if not config_path.exists():
            raise FileNotFoundError(f"Contract file not found: {config_path}")
        with config_path.open("r", encoding="utf-8") as fh:
            config = yaml.safe_load(fh)
        if not isinstance(config, dict):
            raise ValueError(f"Contract must be a YAML mapping, got {type(config)}")
        required_sections = ["endpoint", "schema", "snowflake_target"]
        for section in required_sections:
            if section not in config:
                raise ValueError(f"Contract is missing required section: {section!r}")
        return config

    @staticmethod
    def _extract_records(
        response_json: Any, root_path: str | None
    ) -> list[dict[str, Any]]:
        """Navigate to the list of records within the API response.

        Args:
            response_json: Parsed JSON from the HTTP response.
            root_path: Dotted path to the list of records (e.g. ``"data"``).
                       ``None`` means the response root is the array.
        """
        if root_path is None:
            if isinstance(response_json, list):
                return response_json
            # Some APIs wrap with a top-level key when root_path is null
            return [response_json] if isinstance(response_json, dict) else []

        parts = root_path.split(".")
        current: Any = response_json
        for part in parts:
            if not isinstance(current, dict):
                return []
            current = current.get(part)
            if current is None:
                return []

        if isinstance(current, list):
            return current
        if isinstance(current, dict):
            return [current]
        return []
