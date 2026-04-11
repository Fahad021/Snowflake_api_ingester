from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Mapping from contract type names to the Python built-in types they correspond to.
_TYPE_MAP: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
    "timestamp": str,        # ISO 8601 string
    "unix_timestamp": (int, float),
    "date": str,
}

# Valid action strings
HALT_AND_ALERT = "halt_and_alert"
WARN_AND_CONTINUE = "warn_and_continue"
IGNORE = "ignore"


@dataclass
class FieldTypeMismatch:
    field_name: str
    expected_type: str
    actual_type: str


@dataclass
class DriftReport:
    """Result of a schema drift check against a single record."""

    has_drift: bool = False
    new_fields: list[str] = field(default_factory=list)
    missing_fields: list[str] = field(default_factory=list)
    type_mismatches: list[FieldTypeMismatch] = field(default_factory=list)

    def summary(self) -> str:
        parts: list[str] = []
        if self.new_fields:
            parts.append(f"new_fields={self.new_fields}")
        if self.missing_fields:
            parts.append(f"missing_fields={self.missing_fields}")
        if self.type_mismatches:
            mismatches = [
                f"{m.field_name}(expected={m.expected_type},got={m.actual_type})"
                for m in self.type_mismatches
            ]
            parts.append(f"type_mismatches={mismatches}")
        return "; ".join(parts) if parts else "no drift"


class SchemaDriftError(Exception):
    """Raised when drift is detected and the configured action is ``halt_and_alert``."""

    def __init__(self, report: DriftReport) -> None:
        self.report = report
        super().__init__(f"Schema drift detected: {report.summary()}")


class SchemaDriftDetector:
    """Compares actual API response records against the expected schema from a contract.

    Usage::

        detector = SchemaDriftDetector.from_contract(schema_config)
        for record in records:
            report = detector.check(record)
            detector.handle(report, action="halt_and_alert")
    """

    def __init__(
        self,
        expected_fields: list[dict[str, Any]],
        ignore_extra_fields: bool = False,
    ) -> None:
        self._expected: dict[str, dict[str, Any]] = {
            f["name"]: f for f in expected_fields
        }
        self._ignore_extra = ignore_extra_fields

    @classmethod
    def from_contract(cls, schema_config: dict[str, Any]) -> "SchemaDriftDetector":
        """Construct from the ``schema`` section of an endpoint contract YAML."""
        fields = schema_config.get("fields", [])
        drift_config = schema_config.get("schema_drift", {})
        ignore_extra = drift_config.get("ignore_extra_fields", False)
        return cls(expected_fields=fields, ignore_extra_fields=ignore_extra)

    # ------------------------------------------------------------------

    def check(self, actual_record: dict[str, Any]) -> DriftReport:
        """Validate a single record against the expected schema.

        Returns:
            A :class:`DriftReport` describing any detected drift.
        """
        report = DriftReport()

        actual_keys = set(actual_record.keys())
        expected_keys = set(self._expected.keys())

        # Fields present in the response but not in the contract
        extra = actual_keys - expected_keys
        if extra and not self._ignore_extra:
            report.new_fields = sorted(extra)

        # Fields declared in the contract but absent from the response
        non_nullable_expected = {
            name
            for name, spec in self._expected.items()
            if not spec.get("nullable", True)
        }
        missing = (expected_keys - actual_keys) & non_nullable_expected
        if missing:
            report.missing_fields = sorted(missing)

        # Type mismatches for fields that are present in both
        for field_name in actual_keys & expected_keys:
            value = actual_record[field_name]
            if value is None:
                # Null values are valid for nullable fields; skip type check.
                continue
            expected_type = self._expected[field_name].get("type", "string")
            python_type = _TYPE_MAP.get(expected_type.lower())
            if python_type and not isinstance(value, python_type):
                report.type_mismatches.append(
                    FieldTypeMismatch(
                        field_name=field_name,
                        expected_type=expected_type,
                        actual_type=type(value).__name__,
                    )
                )

        report.has_drift = bool(
            report.new_fields or report.missing_fields or report.type_mismatches
        )
        return report

    def check_batch(self, records: list[dict[str, Any]]) -> DriftReport:
        """Aggregate drift across an entire batch.

        New/missing field sets are unioned across all records; type mismatches
        are deduplicated by field name.
        """
        combined = DriftReport()
        seen_mismatch_fields: set[str] = set()

        for record in records:
            r = self.check(record)
            combined.new_fields = sorted(set(combined.new_fields) | set(r.new_fields))
            combined.missing_fields = sorted(
                set(combined.missing_fields) | set(r.missing_fields)
            )
            for tm in r.type_mismatches:
                if tm.field_name not in seen_mismatch_fields:
                    combined.type_mismatches.append(tm)
                    seen_mismatch_fields.add(tm.field_name)

        combined.has_drift = bool(
            combined.new_fields
            or combined.missing_fields
            or combined.type_mismatches
        )
        return combined

    # ------------------------------------------------------------------

    def handle(self, drift_report: DriftReport, action: str) -> None:
        """Execute the configured drift action.

        Args:
            drift_report: The report returned by :meth:`check` or :meth:`check_batch`.
            action: One of ``halt_and_alert``, ``warn_and_continue``, ``ignore``.

        Raises:
            SchemaDriftError: When ``action`` is ``halt_and_alert`` and drift is found.
            ValueError: When ``action`` is not a recognised value.
        """
        if not drift_report.has_drift:
            return

        action = action.lower()
        summary = drift_report.summary()

        if action == IGNORE:
            return

        if action == WARN_AND_CONTINUE:
            logger.warning("Schema drift detected (warn_and_continue): %s", summary)
            return

        if action == HALT_AND_ALERT:
            logger.error("Schema drift detected (halt_and_alert): %s", summary)
            raise SchemaDriftError(drift_report)

        raise ValueError(
            f"Unknown drift action: {action!r}. "
            f"Expected one of: {HALT_AND_ALERT!r}, {WARN_AND_CONTINUE!r}, {IGNORE!r}"
        )
