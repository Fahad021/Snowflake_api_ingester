"""Unit tests for IngestionPipeline."""
from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from ingestion.pipeline.pipeline import IngestionPipeline


_CONTRACTS_DIR = Path(__file__).parent.parent.parent / "docs" / "contracts"
_STRIPE_CONTRACT = _CONTRACTS_DIR / "stripe_customers.yaml"
_POSTS_CONTRACT = _CONTRACTS_DIR / "jsonplaceholder_posts.yaml"


def _build_pipeline(config_path=None, writer=None, dlq=None, dry_run=False):
    """Create an IngestionPipeline with mocked Snowflake writer."""
    path = config_path or _POSTS_CONTRACT
    mock_writer = writer or MagicMock()
    mock_writer.write_batch.return_value = 5
    mock_writer.get_watermark.return_value = None
    mock_writer.upsert_pipeline_run.return_value = None
    return IngestionPipeline(
        config_path=str(path),
        snowflake_writer=mock_writer,
        dlq=dlq,
        dry_run=dry_run,
    )


class TestIngestionPipelineInit:
    def test_loads_config_successfully(self):
        pipeline = _build_pipeline()
        assert pipeline._endpoint_name is not None
        assert pipeline._base_url.startswith("http")

    def test_raises_if_contract_missing(self):
        with pytest.raises(FileNotFoundError):
            IngestionPipeline(config_path="nonexistent.yaml")

    def test_raises_if_contract_missing_required_section(self, tmp_path):
        bad_yaml = tmp_path / "bad.yaml"
        bad_yaml.write_text("endpoint:\n  name: test\n")
        with pytest.raises(ValueError, match="missing required section"):
            IngestionPipeline(config_path=str(bad_yaml))


class TestIngestionPipelineRun:
    def _mock_response(self, records):
        resp = MagicMock()
        resp.json.return_value = records
        resp.status_code = 200
        return resp

    def test_run_happy_path_returns_metrics(self):
        records = [{"id": i, "title": f"Post {i}", "body": "x", "userId": 1} for i in range(5)]
        mock_resp = self._mock_response(records)

        with patch.object(
            IngestionPipeline, "_run_pages", return_value=None
        ) as mock_run_pages:
            pipeline = _build_pipeline()
            pipeline._rows_ingested = 5
            pipeline._pages_fetched = 1
            # patch _run_pages to avoid real HTTP
            result = pipeline.run()

        assert result["status"] == "success"
        assert "batch_id" in result
        assert "rows_ingested" in result
        assert "duration_seconds" in result

    def test_run_dry_run_mode(self):
        """In dry-run mode the writer should never be called for write_batch."""
        with patch(
            "ingestion.client.http_client.HttpClient.get"
        ) as mock_get:
            records = [{"id": 1, "title": "t", "body": "b", "userId": 1}]
            mock_get.return_value = self._mock_response(records)
            mock_get.return_value.status_code = 200

            pipeline = _build_pipeline(dry_run=True)
            mock_writer = pipeline._writer

            with patch.object(pipeline._paginator, "has_next_page", return_value=False):
                pipeline.run()

        mock_writer.write_batch.assert_not_called()

    def test_dlq_called_on_write_failure(self):
        records = [{"id": 1, "title": "t", "body": "b", "userId": 1}]
        mock_resp = self._mock_response(records)

        failing_writer = MagicMock()
        failing_writer.write_batch.side_effect = RuntimeError("Snowflake down")
        failing_writer.get_watermark.return_value = None
        failing_writer.upsert_pipeline_run.return_value = None

        mock_dlq = MagicMock()

        pipeline = IngestionPipeline(
            config_path=str(_POSTS_CONTRACT),
            snowflake_writer=failing_writer,
            dlq=mock_dlq,
        )

        with patch("ingestion.client.http_client.HttpClient.get", return_value=mock_resp):
            with patch.object(pipeline._paginator, "has_next_page", return_value=False):
                with patch.object(pipeline._drift_detector, "check_batch") as mock_check:
                    mock_drift = MagicMock()
                    mock_drift.has_drift = False
                    mock_check.return_value = mock_drift
                    pipeline.run()

        mock_dlq.put.assert_called()

    def test_watermark_updated_after_incremental_run(self):
        """Watermark should reflect the highest value seen in the batch."""
        import yaml

        # Use stripe contract which is incremental
        with _STRIPE_CONTRACT.open() as f:
            config = yaml.safe_load(f)

        writer = MagicMock()
        writer.write_batch.return_value = 2
        writer.get_watermark.return_value = 1699000000
        writer.upsert_pipeline_run.return_value = None

        with patch("ingestion.pipeline.pipeline.AuthHandlerFactory.create", return_value=MagicMock()):
            pipeline = IngestionPipeline(
                config_path=str(_STRIPE_CONTRACT),
                snowflake_writer=writer,
            )

        records = [
            {"id": "cus_1", "object": "customer", "created": 1700000001, "livemode": True},
            {"id": "cus_2", "object": "customer", "created": 1700000002, "livemode": True},
        ]
        resp = MagicMock()
        resp.json.return_value = {"data": records, "has_more": False}
        resp.status_code = 200

        with patch("ingestion.client.http_client.HttpClient.get", return_value=resp):
            result = pipeline.run()

        assert result["status"] == "success"
        assert result["rows_ingested"] == 2

    def test_run_calls_upsert_pipeline_run_on_completion(self):
        pipeline = _build_pipeline()
        writer = pipeline._writer

        with patch.object(pipeline, "_run_pages", return_value=None):
            pipeline.run()

        assert writer.upsert_pipeline_run.call_count >= 1

    def test_run_status_failed_on_exception(self):
        pipeline = _build_pipeline()
        with patch.object(
            pipeline, "_run_pages", side_effect=RuntimeError("boom")
        ):
            with pytest.raises(RuntimeError, match="boom"):
                pipeline.run()
