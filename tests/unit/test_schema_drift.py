"""Unit tests for schema drift detection."""
from __future__ import annotations

import pytest

from ingestion.schema.drift import (
    DriftReport,
    FieldTypeMismatch,
    SchemaDriftDetector,
    SchemaDriftError,
)

_FIELDS = [
    {"name": "id", "type": "string", "nullable": False},
    {"name": "email", "type": "string", "nullable": True},
    {"name": "created", "type": "unix_timestamp", "nullable": False},
    {"name": "livemode", "type": "boolean", "nullable": False},
    {"name": "amount", "type": "number", "nullable": True},
]


def _make_detector(**kwargs):
    return SchemaDriftDetector(expected_fields=_FIELDS, **kwargs)


class TestSchemaDriftDetectorCheck:
    def test_no_drift_on_matching_record(self):
        detector = _make_detector()
        record = {
            "id": "cus_123",
            "email": "user@example.com",
            "created": 1700000000,
            "livemode": True,
            "amount": 9.99,
        }
        report = detector.check(record)
        assert report.has_drift is False
        assert report.new_fields == []
        assert report.missing_fields == []
        assert report.type_mismatches == []

    def test_new_field_detected(self):
        detector = _make_detector()
        record = {
            "id": "cus_123",
            "email": "user@example.com",
            "created": 1700000000,
            "livemode": True,
            "amount": 5.0,
            "new_surprise_field": "unexpected",
        }
        report = detector.check(record)
        assert report.has_drift is True
        assert "new_surprise_field" in report.new_fields

    def test_missing_non_nullable_field_detected(self):
        detector = _make_detector()
        record = {
            "id": "cus_123",
            "email": "user@example.com",
            # "created" is missing — it is non-nullable
            "livemode": True,
        }
        report = detector.check(record)
        assert report.has_drift is True
        assert "created" in report.missing_fields

    def test_missing_nullable_field_not_reported(self):
        detector = _make_detector()
        record = {
            "id": "cus_123",
            # email is nullable and absent — should NOT be in missing_fields
            "created": 1700000000,
            "livemode": True,
        }
        report = detector.check(record)
        assert "email" not in report.missing_fields

    def test_type_mismatch_detected(self):
        detector = _make_detector()
        record = {
            "id": 12345,  # should be string
            "email": "user@example.com",
            "created": 1700000000,
            "livemode": True,
        }
        report = detector.check(record)
        assert report.has_drift is True
        mismatched_fields = [tm.field_name for tm in report.type_mismatches]
        assert "id" in mismatched_fields

    def test_null_value_skips_type_check(self):
        detector = _make_detector()
        record = {
            "id": "cus_123",
            "email": None,  # nullable field set to None — no type error
            "created": 1700000000,
            "livemode": True,
        }
        report = detector.check(record)
        assert all(tm.field_name != "email" for tm in report.type_mismatches)

    def test_boolean_field_type_mismatch(self):
        detector = _make_detector()
        record = {
            "id": "cus_123",
            "created": 1700000000,
            "livemode": "true",  # string instead of boolean
        }
        report = detector.check(record)
        mismatched = [tm.field_name for tm in report.type_mismatches]
        assert "livemode" in mismatched

    def test_ignore_extra_fields_flag(self):
        detector = SchemaDriftDetector(
            expected_fields=_FIELDS, ignore_extra_fields=True
        )
        record = {
            "id": "cus_123",
            "created": 1700000000,
            "livemode": True,
            "totally_new": "value",
        }
        report = detector.check(record)
        assert report.new_fields == []

    def test_drift_report_summary_no_drift(self):
        report = DriftReport()
        assert report.summary() == "no drift"

    def test_drift_report_summary_with_drift(self):
        report = DriftReport(
            has_drift=True,
            new_fields=["extra"],
            missing_fields=["required"],
            type_mismatches=[
                FieldTypeMismatch("id", "string", "int")
            ],
        )
        summary = report.summary()
        assert "extra" in summary
        assert "required" in summary
        assert "id" in summary


class TestSchemaDriftDetectorHandle:
    def _report_with_drift(self):
        return DriftReport(has_drift=True, new_fields=["unexpected"])

    def test_handle_ignore_does_not_raise(self):
        detector = _make_detector()
        report = self._report_with_drift()
        detector.handle(report, action="ignore")  # Should not raise

    def test_handle_warn_and_continue_does_not_raise(self):
        detector = _make_detector()
        report = self._report_with_drift()
        detector.handle(report, action="warn_and_continue")  # Should not raise

    def test_handle_halt_and_alert_raises_schema_drift_error(self):
        detector = _make_detector()
        report = self._report_with_drift()
        with pytest.raises(SchemaDriftError) as exc_info:
            detector.handle(report, action="halt_and_alert")
        assert exc_info.value.report is report

    def test_handle_no_drift_never_raises(self):
        detector = _make_detector()
        report = DriftReport(has_drift=False)
        detector.handle(report, action="halt_and_alert")  # Should not raise

    def test_handle_unknown_action_raises_value_error(self):
        detector = _make_detector()
        report = self._report_with_drift()
        with pytest.raises(ValueError, match="Unknown drift action"):
            detector.handle(report, action="unknown_action")


class TestSchemaDriftDetectorCheckBatch:
    def test_batch_aggregates_across_records(self):
        detector = _make_detector()
        records = [
            {"id": "cus_1", "created": 1700000000, "livemode": True},
            {"id": "cus_2", "created": 1700000001, "livemode": False, "new_col": "x"},
        ]
        report = detector.check_batch(records)
        assert report.has_drift is True
        assert "new_col" in report.new_fields

    def test_batch_deduplicates_type_mismatches(self):
        detector = _make_detector()
        records = [
            {"id": 1, "created": 1700000000, "livemode": True},
            {"id": 2, "created": 1700000001, "livemode": True},
        ]
        report = detector.check_batch(records)
        # Both records have id as int — should only report once
        id_mismatches = [tm for tm in report.type_mismatches if tm.field_name == "id"]
        assert len(id_mismatches) == 1

    def test_from_contract_parses_schema_section(self):
        schema_config = {
            "fields": [
                {"name": "id", "type": "string", "nullable": False}
            ],
            "schema_drift": {"ignore_extra_fields": True},
        }
        detector = SchemaDriftDetector.from_contract(schema_config)
        assert isinstance(detector, SchemaDriftDetector)
        assert detector._ignore_extra is True
