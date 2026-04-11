# Snowflake API Ingester

A production-grade, config-driven pipeline for ingesting data from REST API endpoints into Snowflake.

## Repository Structure

```
.
├── ingestion/          # Core ingestion modules (auth, HTTP client, pagination, writer)
├── transforms/         # dbt models and post-load transformation logic
├── infra/              # Terraform for Snowflake environments, RBAC, and CI infra
├── tests/              # Unit and integration tests
└── docs/
    ├── adr/            # Architecture Decision Records
    └── contracts/      # YAML data contracts per endpoint
```

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in your credentials
python -m ingestion.pipeline --config docs/contracts/example_endpoint.yaml
```

## Key Design Decisions

See [`docs/adr/001-ingestion-architecture.md`](docs/adr/001-ingestion-architecture.md) for the full Architecture Decision Record covering:

- Raw / staging / curated Snowflake schema strategy
- Orchestration tool selection (Airflow)
- Auth handler approach
- Incremental vs. full-refresh strategies

## Branching Strategy

| Branch | Purpose |
|--------|---------|
| `main` | Production-ready code; protected, requires PR + review |
| `develop` | Integration branch for feature work |
| `feature/*` | Individual epic/feature branches |
| `hotfix/*` | Emergency production patches |
