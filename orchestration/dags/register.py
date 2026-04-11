"""Airflow DAG registration file.

This module is placed in Airflow's DAGs folder. The scheduler scans it and
discovers all DAGs injected into the module globals by :func:`register_dags`.
"""
from orchestration.dag_factory import register_dags

register_dags(globals())
