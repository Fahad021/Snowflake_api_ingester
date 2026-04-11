from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import snowflake.connector
    from snowflake.connector import DictCursor
except ImportError:  # pragma: no cover
    snowflake = None  # type: ignore[assignment]
    DictCursor = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

_METADATA_COLUMNS = ("_ingested_at", "_source_endpoint", "_batch_id")

_SF_TYPE_MAP: dict[str, str] = {
    "string": "VARCHAR",
    "integer": "NUMBER",
    "number": "FLOAT",
    "boolean": "BOOLEAN",
    "object": "VARIANT",
    "array": "VARIANT",
    "timestamp": "TIMESTAMP_NTZ",
    "unix_timestamp": "NUMBER",
    "date": "DATE",
}


def _map_sf_type(field_type: str) -> str:
    return _SF_TYPE_MAP.get(field_type.lower(), "VARIANT")


class SnowflakeWriter:
    """Writes batches of records to a Snowflake table via an internal stage.

    Workflow for each batch:
    1. Serialize records to a newline-delimited JSON (NDJSON) file.
    2. PUT the file to an internal Snowflake stage.
    3. COPY INTO the target table from the stage.
    4. Remove the staged file.

    Usage::

        with SnowflakeWriter.from_env() as writer:
            writer.ensure_table_exists(target_config, schema_fields)
            writer.write_batch(records, target_config, batch_id="abc123")
    """

    def __init__(self, connection: Any) -> None:
        self._conn = connection

    # ------------------------------------------------------------------
    # Factory helpers
    # ------------------------------------------------------------------

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "SnowflakeWriter":
        """Create a writer from an explicit configuration dict."""
        if snowflake is None:
            raise ImportError(
                "snowflake-connector-python is not installed. "
                "Install it with: pip install snowflake-connector-python"
            )
        conn = snowflake.connector.connect(**config)
        return cls(conn)

    @classmethod
    def from_env(cls) -> "SnowflakeWriter":
        """Create a writer reading credentials from environment variables.

        Required env vars:
            SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PASSWORD (or SNOWFLAKE_PRIVATE_KEY_PATH),
            SNOWFLAKE_WAREHOUSE, SNOWFLAKE_DATABASE, SNOWFLAKE_SCHEMA, SNOWFLAKE_ROLE (optional)
        """
        params: dict[str, Any] = {
            "account": os.environ["SNOWFLAKE_ACCOUNT"],
            "user": os.environ["SNOWFLAKE_USER"],
            "warehouse": os.environ.get("SNOWFLAKE_WAREHOUSE"),
            "database": os.environ.get("SNOWFLAKE_DATABASE"),
            "schema": os.environ.get("SNOWFLAKE_SCHEMA"),
        }
        role = os.environ.get("SNOWFLAKE_ROLE")
        if role:
            params["role"] = role

        private_key_path = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PATH")
        if private_key_path:
            params["private_key_path"] = private_key_path
            passphrase = os.environ.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE")
            if passphrase:
                params["private_key_passphrase"] = passphrase
        else:
            params["password"] = os.environ["SNOWFLAKE_PASSWORD"]

        return cls.from_config(params)

    # ------------------------------------------------------------------
    # Table management
    # ------------------------------------------------------------------

    def ensure_table_exists(
        self,
        target_config: dict[str, Any],
        schema_fields: list[dict[str, Any]],
    ) -> None:
        """Issue CREATE TABLE IF NOT EXISTS for the target table.

        Args:
            target_config: The ``snowflake_target`` section from the endpoint contract.
            schema_fields: The ``schema.fields`` list from the contract.
        """
        database = target_config["database"]
        schema = target_config["schema"]
        table = target_config["table"]
        fq_table = f"{database}.{schema}.{table}"

        col_defs: list[str] = []
        for field in schema_fields:
            sf_type = _map_sf_type(field.get("type", "string"))
            nullable = "NULL" if field.get("nullable", True) else "NOT NULL"
            col_defs.append(f'    "{field["name"].upper()}" {sf_type} {nullable}')

        # Metadata columns
        col_defs += [
            "    _INGESTED_AT TIMESTAMP_NTZ NOT NULL",
            "    _SOURCE_ENDPOINT VARCHAR NOT NULL",
            "    _BATCH_ID VARCHAR NOT NULL",
        ]

        ddl = (
            f"CREATE TABLE IF NOT EXISTS {fq_table} (\n"
            + ",\n".join(col_defs)
            + "\n)"
        )
        logger.info("Ensuring table exists: %s", fq_table)
        with self._conn.cursor() as cur:
            cur.execute(ddl)

    def ensure_stage_exists(self, stage_name: str) -> None:
        """Create an internal stage if it does not already exist."""
        clean = stage_name.lstrip("@")
        with self._conn.cursor() as cur:
            cur.execute(f"CREATE STAGE IF NOT EXISTS {clean} FILE_FORMAT = (TYPE = JSON)")

    # ------------------------------------------------------------------
    # Batch write
    # ------------------------------------------------------------------

    def write_batch(
        self,
        records: list[dict[str, Any]],
        target_config: dict[str, Any],
        batch_id: str | None = None,
        source_endpoint: str = "",
    ) -> int:
        """Serialize ``records`` to NDJSON, PUT to stage, and COPY INTO table.

        Returns:
            Number of rows successfully loaded.
        """
        if not records:
            logger.info("write_batch called with empty records list; skipping.")
            return 0

        batch_id = batch_id or str(uuid.uuid4())
        ingested_at = datetime.now(timezone.utc).isoformat()

        # Inject metadata into every record
        enriched = []
        for record in records:
            row = dict(record)
            row["_ingested_at"] = ingested_at
            row["_source_endpoint"] = source_endpoint
            row["_batch_id"] = batch_id
            enriched.append(row)

        stage_name = target_config.get("stage_name", "@~")
        database = target_config["database"]
        schema = target_config["schema"]
        table = target_config["table"]
        fq_table = f"{database}.{schema}.{table}"

        ndjson_path = self._write_ndjson(enriched, batch_id)
        try:
            self._put_file(ndjson_path, stage_name)
            rows_loaded = self._copy_into(ndjson_path, stage_name, fq_table)
            self._remove_staged_file(ndjson_path, stage_name)
        finally:
            ndjson_path.unlink(missing_ok=True)

        logger.info(
            "Batch %s: loaded %d rows into %s", batch_id, rows_loaded, fq_table
        )
        return rows_loaded

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _write_ndjson(self, records: list[dict[str, Any]], batch_id: str) -> Path:
        """Write records to a local NDJSON file and return its path."""
        # Use a directory relative to the current working directory to avoid /tmp
        staging_dir = Path.cwd() / ".snowflake_stage_tmp"
        staging_dir.mkdir(parents=True, exist_ok=True)
        path = staging_dir / f"batch_{batch_id}.ndjson"
        with path.open("w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record, default=str) + "\n")
        logger.debug("NDJSON written to %s (%d records)", path, len(records))
        return path

    def _put_file(self, local_path: Path, stage_name: str) -> None:
        put_sql = (
            f"PUT 'file://{local_path.resolve()}' "
            f"{stage_name} "
            f"OVERWRITE = TRUE AUTO_COMPRESS = TRUE"
        )
        logger.debug("PUT: %s", put_sql)
        with self._conn.cursor() as cur:
            cur.execute(put_sql)

    def _copy_into(
        self, local_path: Path, stage_name: str, fq_table: str
    ) -> int:
        filename = local_path.name
        copy_sql = f"""
            COPY INTO {fq_table}
            FROM {stage_name}/{filename}.gz
            FILE_FORMAT = (
                TYPE = JSON
                STRIP_OUTER_ARRAY = FALSE
            )
            MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE
            ON_ERROR = SKIP_FILE
        """
        logger.debug("COPY INTO: %s", copy_sql.strip())
        with self._conn.cursor(DictCursor) as cur:
            cur.execute(copy_sql)
            results = cur.fetchall()

        rows_loaded = sum(
            int(row.get("rows_loaded", 0))
            for row in results
            if isinstance(row, dict)
        )
        return rows_loaded

    def _remove_staged_file(self, local_path: Path, stage_name: str) -> None:
        filename = local_path.name
        remove_sql = f"REMOVE {stage_name}/{filename}.gz"
        with self._conn.cursor() as cur:
            cur.execute(remove_sql)

    # ------------------------------------------------------------------
    # Watermark helpers
    # ------------------------------------------------------------------

    def get_watermark(
        self,
        pipeline_table: str,
        endpoint_name: str,
    ) -> Any | None:
        """Retrieve the last watermark value for an incremental pipeline."""
        sql = f"""
            SELECT MAX_WATERMARK
            FROM {pipeline_table}
            WHERE ENDPOINT_NAME = %s
            ORDER BY STARTED_AT DESC
            LIMIT 1
        """
        with self._conn.cursor() as cur:
            cur.execute(sql, (endpoint_name,))
            row = cur.fetchone()
        return row[0] if row else None

    def upsert_pipeline_run(
        self,
        pipeline_table: str,
        run_record: dict[str, Any],
    ) -> None:
        """Insert or update a pipeline run record."""
        cols = ", ".join(run_record.keys())
        vals = ", ".join(["%s"] * len(run_record))
        sql = f"INSERT INTO {pipeline_table} ({cols}) VALUES ({vals})"
        with self._conn.cursor() as cur:
            cur.execute(sql, list(run_record.values()))

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def close(self) -> None:
        if self._conn and hasattr(self._conn, "is_closed") and not self._conn.is_closed():
            self._conn.close()
            logger.debug("Snowflake connection closed.")

    def __enter__(self) -> "SnowflakeWriter":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()
