# Snowflake API Ingester

A production-grade data ingestion platform that pulls data from configurable REST API endpoints and loads it into Snowflake's raw landing zone.

## Overview

This project provides a fully parameterized pipeline framework where onboarding a new API endpoint requires only adding a YAML config file — no code changes needed.

## Repository Structure

```
├── ingestion/          # HTTP clients, auth handlers, pagination, pipeline logic
├── transforms/         # dbt models, data flattening, schema normalization
├── infra/              # Terraform configs, Snowflake DDL, RBAC definitions
├── tests/              # Unit, integration, and contract tests
├── docs/               # Architecture Decision Records (ADRs), runbooks
│   └── contracts/      # YAML data contracts per API endpoint
└── .gitignore
```

## Key Features

- **Auth handler**: OAuth2, API Key, Basic Auth, JWT with secret rotation support
- **HTTP client**: Exponential backoff, configurable timeouts, connection pooling
- **Pagination**: Cursor, offset/limit, and link-header strategies
- **Snowflake writer**: Bulk `PUT + COPY INTO` for high-throughput ingestion
- **Schema drift detection**: Alerts on API response shape changes
- **Dead Letter Queue (DLQ)**: Failed records captured with error context
- **Orchestration**: Airflow DAGs generated dynamically from endpoint YAML configs
- **CI/CD**: GitHub Actions pipeline (lint → test → Docker build → deploy)

## Branching Strategy

| Branch | Purpose |
|--------|---------|
| `main` | Production-ready code |
| `develop` | Integration branch |
| `feature/*` | Feature branches merged into `develop` |
| `hotfix/*` | Emergency fixes merged directly into `main` |

## Getting Started

```bash
# Clone the repo
git clone https://github.com/Fahad021/Snowflake_api_ingester.git
cd Snowflake_api_ingester

# Create a virtual environment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# Install dependencies (once requirements.txt is added)
pip install -r requirements.txt
```

## Documentation

- [Architecture Decision Record (ADR-001)](docs/ADR-001-ingestion-architecture.md)
- Data contracts are stored in [`docs/contracts/`](docs/contracts/)