"""DAG factory: scans docs/contracts/ and creates one Airflow DAG per YAML contract."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

_CONTRACTS_DIR = Path(__file__).parent.parent / "docs" / "contracts"
_DEFAULT_OWNER = "data-engineering"
_DEFAULT_EMAIL = ["data-alerts@company.com"]


def _load_contract(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _make_dag(contract: dict[str, Any], config_path: Path) -> Any:
    """Build and return a single Airflow DAG for one endpoint contract.

    The function imports Airflow lazily so that this module can be imported
    in environments where Airflow is not installed (e.g. unit tests).
    """
    from airflow import DAG  # noqa: PLC0415
    from airflow.operators.python import PythonOperator  # noqa: PLC0415

    endpoint_cfg = contract["endpoint"]
    sla_cfg = contract.get("sla", {})

    dag_id: str = endpoint_cfg["name"]
    frequency_minutes: int = int(sla_cfg.get("ingestion_frequency_minutes", 60))
    schedule = timedelta(minutes=frequency_minutes)

    default_args = {
        "owner": _DEFAULT_OWNER,
        "email": _DEFAULT_EMAIL,
        "email_on_failure": True,
        "email_on_retry": False,
        "retries": 3,
        "retry_delay": timedelta(minutes=5),
        "depends_on_past": False,
    }

    dag = DAG(
        dag_id=dag_id,
        default_args=default_args,
        description=endpoint_cfg.get("description", ""),
        schedule_interval=schedule,
        start_date=datetime(2024, 1, 1),
        catchup=False,
        tags=["api-ingestion", endpoint_cfg.get("owner", _DEFAULT_OWNER)],
    )

    config_path_str = str(config_path.resolve())

    def _run_pipeline(**kwargs: Any) -> dict[str, Any]:
        from ingestion.pipeline.pipeline import IngestionPipeline  # noqa: PLC0415

        pipeline = IngestionPipeline(config_path=config_path_str)
        return pipeline.run()

    with dag:
        PythonOperator(
            task_id=f"ingest_{dag_id}",
            python_callable=_run_pipeline,
            provide_context=True,
        )

    return dag


class DagFactory:
    """Scans the contracts directory and produces one DAG per YAML contract."""

    def __init__(self, contracts_dir: str | Path | None = None) -> None:
        self._contracts_dir = Path(contracts_dir) if contracts_dir else _CONTRACTS_DIR

    def create_all_dags(self) -> dict[str, Any]:
        """Return a mapping of ``{dag_id: DAG}`` for every discovered contract.

        Invalid or unparseable contracts are skipped with a warning.
        """
        dags: dict[str, Any] = {}
        contract_files = sorted(self._contracts_dir.glob("*.yaml"))

        if not contract_files:
            logger.warning(
                "No contract YAML files found in %s", self._contracts_dir
            )

        for path in contract_files:
            try:
                contract = _load_contract(path)
                dag = _make_dag(contract, path)
                dag_id: str = contract["endpoint"]["name"]
                dags[dag_id] = dag
                logger.info("Registered DAG: %s (from %s)", dag_id, path.name)
            except Exception as exc:
                logger.error(
                    "Failed to create DAG from %s: %s", path.name, exc, exc_info=True
                )

        return dags


def register_dags(globals_dict: dict[str, Any]) -> None:
    """Inject all DAGs produced by :class:`DagFactory` into *globals_dict*.

    Airflow discovers DAGs by scanning Python module globals for DAG objects.
    Call this from a DAG file as::

        from orchestration.dag_factory import register_dags
        register_dags(globals())
    """
    factory = DagFactory()
    for dag_id, dag in factory.create_all_dags().items():
        globals_dict[dag_id] = dag
