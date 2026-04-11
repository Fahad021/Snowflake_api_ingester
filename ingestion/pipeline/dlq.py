from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


class DeadLetterQueue:
    """Stores records that failed during ingestion for later inspection and replay.

    Supports two backends:
    - ``file``: Appends failed records as JSONL to a local file.
    - ``snowflake``: Inserts rows into ``RAW.PIPELINE.DLQ``.

    Usage::

        dlq = DeadLetterQueue.file_backend("dlq.jsonl", endpoint_name="stripe_customers")
        dlq.put(record=bad_record, error=exc, context={"page": 3})
        dlq.replay(callback=pipeline.process_record)
    """

    _BACKEND_FILE = "file"
    _BACKEND_SNOWFLAKE = "snowflake"

    def __init__(
        self,
        backend: str,
        endpoint_name: str,
        file_path: Path | None = None,
        snowflake_writer: Any | None = None,
        dlq_table: str = "RAW.PIPELINE.DLQ",
    ) -> None:
        if backend not in (self._BACKEND_FILE, self._BACKEND_SNOWFLAKE):
            raise ValueError(f"Unknown DLQ backend: {backend!r}")
        self._backend = backend
        self._endpoint_name = endpoint_name
        self._file_path = file_path
        self._snowflake_writer = snowflake_writer
        self._dlq_table = dlq_table

    # ------------------------------------------------------------------
    # Factory constructors
    # ------------------------------------------------------------------

    @classmethod
    def file_backend(
        cls, file_path: str | Path, endpoint_name: str
    ) -> "DeadLetterQueue":
        return cls(
            backend=cls._BACKEND_FILE,
            endpoint_name=endpoint_name,
            file_path=Path(file_path),
        )

    @classmethod
    def snowflake_backend(
        cls,
        snowflake_writer: Any,
        endpoint_name: str,
        dlq_table: str = "RAW.PIPELINE.DLQ",
    ) -> "DeadLetterQueue":
        return cls(
            backend=cls._BACKEND_SNOWFLAKE,
            endpoint_name=endpoint_name,
            snowflake_writer=snowflake_writer,
            dlq_table=dlq_table,
        )

    # ------------------------------------------------------------------
    # Core operations
    # ------------------------------------------------------------------

    def put(
        self,
        record: dict[str, Any],
        error: Exception,
        context: dict[str, Any] | None = None,
        batch_id: str | None = None,
    ) -> str:
        """Write a failed record to the DLQ.

        Args:
            record: The raw API record that could not be processed.
            error: The exception that caused the failure.
            context: Optional dict of additional debugging context (page number, etc.).
            batch_id: The ingestion batch this record belonged to.

        Returns:
            The DLQ entry ID (UUID string).
        """
        dlq_id = str(uuid.uuid4())
        entry: dict[str, Any] = {
            "dlq_id": dlq_id,
            "endpoint_name": self._endpoint_name,
            "batch_id": batch_id or "",
            "record": record,
            "error_type": type(error).__name__,
            "error_message": str(error),
            "context": context or {},
            "created_at": datetime.now(timezone.utc).isoformat(),
            "replayed_at": None,
        }

        if self._backend == self._BACKEND_FILE:
            self._write_to_file(entry)
        else:
            self._write_to_snowflake(entry)

        logger.warning(
            "DLQ entry %s: endpoint=%s error=%s(%s)",
            dlq_id,
            self._endpoint_name,
            type(error).__name__,
            error,
        )
        return dlq_id

    def replay(
        self,
        callback: Callable[[dict[str, Any]], None],
        mark_replayed: bool = True,
    ) -> tuple[int, int]:
        """Replay all un-replayed DLQ entries through ``callback``.

        Args:
            callback: Function that accepts a raw record dict.
            mark_replayed: If True, updates the ``replayed_at`` timestamp on success.

        Returns:
            Tuple of (success_count, failure_count).
        """
        if self._backend == self._BACKEND_FILE:
            return self._replay_from_file(callback, mark_replayed)
        return self._replay_from_snowflake(callback, mark_replayed)

    # ------------------------------------------------------------------
    # File backend
    # ------------------------------------------------------------------

    def _write_to_file(self, entry: dict[str, Any]) -> None:
        assert self._file_path is not None
        self._file_path.parent.mkdir(parents=True, exist_ok=True)
        with self._file_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")

    def _replay_from_file(
        self,
        callback: Callable[[dict[str, Any]], None],
        mark_replayed: bool,
    ) -> tuple[int, int]:
        assert self._file_path is not None
        if not self._file_path.exists():
            return 0, 0

        successes = 0
        failures = 0
        replayed_entries: list[dict[str, Any]] = []

        with self._file_path.open("r", encoding="utf-8") as fh:
            lines = fh.readlines()

        for line in lines:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            if entry.get("replayed_at") is not None:
                replayed_entries.append(entry)
                continue
            try:
                callback(entry["record"])
                successes += 1
                if mark_replayed:
                    entry["replayed_at"] = datetime.now(timezone.utc).isoformat()
            except Exception as exc:
                logger.error(
                    "DLQ replay failed for entry %s: %s", entry.get("dlq_id"), exc
                )
                failures += 1
            replayed_entries.append(entry)

        # Rewrite the file with updated replayed_at timestamps
        if mark_replayed:
            with self._file_path.open("w", encoding="utf-8") as fh:
                for entry in replayed_entries:
                    fh.write(json.dumps(entry, default=str) + "\n")

        logger.info(
            "DLQ file replay complete: success=%d failure=%d", successes, failures
        )
        return successes, failures

    # ------------------------------------------------------------------
    # Snowflake backend
    # ------------------------------------------------------------------

    def _write_to_snowflake(self, entry: dict[str, Any]) -> None:
        import json as _json

        writer = self._snowflake_writer
        row = {
            "DLQ_ID": entry["dlq_id"],
            "ENDPOINT_NAME": entry["endpoint_name"],
            "BATCH_ID": entry["batch_id"],
            "RECORD": _json.dumps(entry["record"], default=str),
            "ERROR_TYPE": entry["error_type"],
            "ERROR_MESSAGE": entry["error_message"],
            "CONTEXT": _json.dumps(entry["context"], default=str),
            "CREATED_AT": entry["created_at"],
        }
        cols = ", ".join(row.keys())
        placeholders = ", ".join(["%s"] * len(row))
        sql = f"INSERT INTO {self._dlq_table} ({cols}) VALUES ({placeholders})"
        with writer._conn.cursor() as cur:
            cur.execute(sql, list(row.values()))

    def _replay_from_snowflake(
        self,
        callback: Callable[[dict[str, Any]], None],
        mark_replayed: bool,
    ) -> tuple[int, int]:
        import json as _json

        writer = self._snowflake_writer
        sql = (
            f"SELECT DLQ_ID, RECORD FROM {self._dlq_table} "
            f"WHERE ENDPOINT_NAME = %s AND REPLAYED_AT IS NULL"
        )
        with writer._conn.cursor() as cur:
            cur.execute(sql, (self._endpoint_name,))
            rows = cur.fetchall()

        successes = 0
        failures = 0
        for dlq_id, record_json in rows:
            try:
                record = _json.loads(record_json)
                callback(record)
                successes += 1
                if mark_replayed:
                    ts = datetime.now(timezone.utc).isoformat()
                    update_sql = (
                        f"UPDATE {self._dlq_table} "
                        f"SET REPLAYED_AT = %s WHERE DLQ_ID = %s"
                    )
                    with writer._conn.cursor() as ucur:
                        ucur.execute(update_sql, (ts, dlq_id))
            except Exception as exc:
                logger.error("DLQ Snowflake replay failed for %s: %s", dlq_id, exc)
                failures += 1

        logger.info(
            "DLQ Snowflake replay complete: success=%d failure=%d", successes, failures
        )
        return successes, failures
