"""Unit tests for DeadLetterQueue."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ingestion.pipeline.dlq import DeadLetterQueue


class TestDeadLetterQueueFilePut:
    def test_put_writes_jsonl_to_file(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="test_ep")

        record = {"id": "rec_1", "value": 42}
        error = ValueError("something went wrong")
        dlq_id = dlq.put(record=record, error=error, context={"page": 1})

        assert dlq_file.exists()
        lines = dlq_file.read_text().strip().split("\n")
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert entry["dlq_id"] == dlq_id
        assert entry["record"] == record
        assert entry["error_type"] == "ValueError"
        assert entry["error_message"] == "something went wrong"
        assert entry["endpoint_name"] == "test_ep"
        assert entry["replayed_at"] is None

    def test_put_multiple_records_appends(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")

        for i in range(3):
            dlq.put(record={"id": i}, error=Exception(f"err {i}"))

        lines = dlq_file.read_text().strip().split("\n")
        assert len(lines) == 3

    def test_put_creates_parent_directories(self, tmp_path):
        dlq_file = tmp_path / "nested" / "deep" / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")
        dlq.put(record={"id": 1}, error=Exception("err"))
        assert dlq_file.exists()

    def test_put_returns_uuid_string(self, tmp_path):
        dlq = DeadLetterQueue.file_backend(
            str(tmp_path / "dlq.jsonl"), endpoint_name="ep"
        )
        dlq_id = dlq.put(record={"id": 1}, error=RuntimeError("oops"))
        # Must be a valid UUID-like string (36 chars with hyphens)
        assert len(dlq_id) == 36
        assert dlq_id.count("-") == 4

    def test_put_stores_context_and_batch_id(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")
        dlq.put(
            record={"id": 99},
            error=RuntimeError("err"),
            context={"page": 7},
            batch_id="batch-abc",
        )
        entry = json.loads(dlq_file.read_text().strip())
        assert entry["context"]["page"] == 7
        assert entry["batch_id"] == "batch-abc"


class TestDeadLetterQueueFileReplay:
    def test_replay_calls_callback_for_each_record(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")

        records = [{"id": i, "val": f"v{i}"} for i in range(3)]
        for rec in records:
            dlq.put(record=rec, error=Exception("err"))

        replayed = []
        success, failure = dlq.replay(callback=replayed.append)

        assert success == 3
        assert failure == 0
        assert len(replayed) == 3
        assert replayed[0]["id"] == 0
        assert replayed[1]["id"] == 1
        assert replayed[2]["id"] == 2

    def test_replay_marks_replayed_at_timestamp(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")
        dlq.put(record={"id": 1}, error=Exception("err"))

        dlq.replay(callback=lambda r: None, mark_replayed=True)

        entry = json.loads(dlq_file.read_text().strip())
        assert entry["replayed_at"] is not None

    def test_replay_skips_already_replayed(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")
        dlq.put(record={"id": 1}, error=Exception("err"))

        called = []
        dlq.replay(callback=called.append)
        first_count = len(called)

        dlq.replay(callback=called.append)
        second_count = len(called) - first_count

        assert first_count == 1
        assert second_count == 0  # already replayed; should be skipped

    def test_replay_counts_failures(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")

        for i in range(2):
            dlq.put(record={"id": i}, error=Exception("err"))

        def bad_callback(record):
            raise RuntimeError("replay failed")

        success, failure = dlq.replay(callback=bad_callback)
        assert success == 0
        assert failure == 2

    def test_replay_empty_file_returns_zeros(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")

        # File doesn't exist yet
        success, failure = dlq.replay(callback=lambda r: None)
        assert success == 0
        assert failure == 0

    def test_replay_in_insertion_order(self, tmp_path):
        dlq_file = tmp_path / "dlq.jsonl"
        dlq = DeadLetterQueue.file_backend(str(dlq_file), endpoint_name="ep")

        for i in range(5):
            dlq.put(record={"seq": i}, error=Exception("err"))

        replayed = []
        dlq.replay(callback=replayed.append)

        assert [r["seq"] for r in replayed] == list(range(5))


class TestDeadLetterQueueInit:
    def test_invalid_backend_raises(self):
        with pytest.raises(ValueError, match="Unknown DLQ backend"):
            DeadLetterQueue(backend="redis", endpoint_name="ep")

    def test_file_backend_classmethod(self, tmp_path):
        dlq = DeadLetterQueue.file_backend(
            str(tmp_path / "dlq.jsonl"), endpoint_name="ep"
        )
        assert dlq._backend == "file"
        assert dlq._endpoint_name == "ep"

    def test_snowflake_backend_classmethod(self):
        mock_writer = MagicMock()
        dlq = DeadLetterQueue.snowflake_backend(
            snowflake_writer=mock_writer, endpoint_name="ep"
        )
        assert dlq._backend == "snowflake"
        assert dlq._snowflake_writer is mock_writer
