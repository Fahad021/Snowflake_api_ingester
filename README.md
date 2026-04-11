# Snowflake API Ingester

[![CI](https://github.com/Fahad021/Snowflake_api_ingester/actions/workflows/ci.yml/badge.svg)](https://github.com/Fahad021/Snowflake_api_ingester/actions/workflows/ci.yml)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/release/python-3110/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A production-grade data ingestion platform that pulls data from configurable REST API endpoints and loads it into Snowflake's raw landing zone. Onboarding a new source requires only a YAML contract — no code changes.

---

## Overview

The ingester is a fully parameterized pipeline framework built around declarative YAML **data contracts**. Each contract describes an API endpoint's authentication, pagination strategy, target Snowflake table, schema, SLA requirements, and schema-drift handling. At runtime the `IngestionPipeline` class reads the contract and orchestrates the full extract-load cycle.

**Key capabilities:**
- Pluggable auth (OAuth2, API Key, Basic, JWT)
- Automatic retry with exponential back-off and `Retry-After` support
- Cursor, offset/limit, and Link-header pagination
- Bulk `PUT + COPY INTO` Snowflake writes
- Schema drift detection with configurable halt / warn / ignore actions
- Dead Letter Queue (file and Snowflake backends)
- Airflow DAGs auto-generated from contracts
- Structured observability via structlog + Snowflake run table
- Terraform-managed infrastructure + RBAC SQL scripts

---

## Repository Structure

```
Snowflake_api_ingester/
├── ingestion/                   # Core pipeline packages
│   ├── auth/                    #   OAuth2, API Key, Basic, JWT handlers
│   ├── client/                  #   Hardened HTTP client (tenacity retries)
│   ├── pagination/              #   Cursor, offset/limit, Link-header paginators
│   ├── pipeline/                #   IngestionPipeline, DeadLetterQueue
│   ├── schema/                  #   Schema drift detector
│   ├── snowflake/               #   SnowflakeWriter (PUT + COPY INTO)
│   └── observability/           #   PipelineLogger, FreshnessMonitor
├── orchestration/               # Airflow integration
│   ├── dag_factory.py           #   Generates one DAG per contract
│   ├── dags/                    #   register.py — the Airflow DAG file
│   └── sensors/                 #   ApiFreshnessSensor
├── transforms/                  # Post-load transforms (dbt models, flattening)
├── infra/
│   ├── snowflake/ddl/           #   Schema SQL, RBAC grants
│   └── terraform/               #   Snowflake provider, network policies
├── docs/
│   ├── contracts/               #   YAML data contracts (one per endpoint)
│   │   ├── stripe_customers.yaml
│   │   ├── jsonplaceholder_posts.yaml
│   │   └── github_public_events.yaml
│   ├── security/                #   Network policy, PII masking docs
│   └── ADR-001-ingestion-architecture.md
├── tests/
│   └── unit/                    #   pytest unit tests for every module
├── Dockerfile                   # Multi-stage Docker image
├── .github/workflows/ci.yml     # CI: lint → test → Docker build
├── requirements.txt
└── setup.py
```

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Airflow Scheduler                            │
│  orchestration/dags/register.py  ←  DagFactory scans contracts/    │
└────────────────────────────┬────────────────────────────────────────┘
                             │  triggers
                             ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      IngestionPipeline                              │
│                                                                     │
│   ┌──────────┐   ┌─────────────┐   ┌────────────┐   ┌──────────┐  │
│   │  Auth    │──▶│  HttpClient │──▶│ Paginator  │──▶│  Schema  │  │
│   │ Handler  │   │  (tenacity) │   │ (cursor /  │   │  Drift   │  │
│   └──────────┘   └─────────────┘   │ offset /   │   │ Detector │  │
│                                     │ link-hdr)  │   └────┬─────┘  │
│                                     └────────────┘        │        │
│                                                           ▼        │
│   ┌──────────────────────────────────────────────────────────────┐ │
│   │              SnowflakeWriter                                  │ │
│   │   PUT (NDJSON) → Internal Stage → COPY INTO target table      │ │
│   └──────────────────────────────────────────────────────────────┘ │
│                        │  on failure                               │
│                        ▼                                           │
│   ┌──────────────────────────────┐   ┌────────────────────────┐   │
│   │   DeadLetterQueue (DLQ)      │   │  PipelineLogger        │   │
│   │   file | Snowflake backend   │   │  structlog + SF table  │   │
│   └──────────────────────────────┘   └────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘
                             │
                             ▼
              Snowflake RAW layer  (RAW.<schema>.<table>)
```

---

## Quick Start

```bash
# 1. Clone
git clone https://github.com/Fahad021/Snowflake_api_ingester.git
cd Snowflake_api_ingester

# 2. Virtual environment
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set required environment variables
export SNOWFLAKE_ACCOUNT=myorg-myaccount
export SNOWFLAKE_USER=svc_ingester
export SNOWFLAKE_PASSWORD=****
export SNOWFLAKE_WAREHOUSE=INGESTION_WH
export SNOWFLAKE_DATABASE=RAW
export SNOWFLAKE_SCHEMA=PIPELINE

# 5. Run a pipeline (dry-run)
python -c "
from ingestion.pipeline.pipeline import IngestionPipeline
p = IngestionPipeline('docs/contracts/jsonplaceholder_posts.yaml', dry_run=True)
print(p.run())
"
```

---

## Configuration — Adding a New Endpoint

Create a YAML file in `docs/contracts/<endpoint_name>.yaml`. The Airflow DAG factory and pipeline runtime discover it automatically.

Minimal structure:

```yaml
endpoint:
  name: my_api_endpoint
  url: "https://api.example.com/v1/data"
  method: GET

auth:
  type: api_key          # see Auth Methods below
  header: X-Api-Key
  secret_manager_key: my_api/secret_key

pagination:
  strategy: cursor
  cursor_param: after
  cursor_response_path: meta.next_cursor
  per_page_param: limit
  per_page_default: 100

sla:
  ingestion_frequency_minutes: 60
  freshness_threshold_minutes: 120

ingestion_strategy:
  type: incremental
  watermark_column: updated_at

schema:
  format: json
  root_path: data
  fields:
    - name: id
      type: string
      nullable: false

snowflake_target:
  database: RAW
  schema: MY_SOURCE
  table: MY_TABLE
  load_method: copy_into

schema_drift:
  enabled: true
  action: warn_and_continue
```

---

## Auth Methods

| Type | Config key | Description |
|------|-----------|-------------|
| `none` | — | Public endpoint, no auth |
| `api_key` | `api_key` / env var | Header or query-param API key |
| `basic` | `username`, `password` | HTTP Basic (`Authorization: Basic …`) |
| `oauth2` | `token_url`, `client_id`, `client_secret` | Client-credentials grant, auto-refresh |
| `jwt` | `secret`, `algorithm` | HS256/RS256 Bearer token, auto-renewal |

---

## Pagination Strategies

| Strategy | Config value | When to use |
|----------|-------------|-------------|
| None | `none` | Single-page endpoints |
| Cursor | `cursor` | Stripe-style `starting_after` / `has_more` |
| Offset / Limit | `offset_limit` | Page number or raw offset increment |
| Link Header | `link_header` | GitHub-style RFC 5988 `Link: <url>; rel="next"` |

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `SNOWFLAKE_ACCOUNT` | ✅ | Snowflake account identifier (e.g. `org-account`) |
| `SNOWFLAKE_USER` | ✅ | Service account username |
| `SNOWFLAKE_PASSWORD` | ✅* | Password (* or use private key below) |
| `SNOWFLAKE_PRIVATE_KEY_PATH` | ✅* | Path to RSA private key PEM file |
| `SNOWFLAKE_WAREHOUSE` | ✅ | Virtual warehouse name |
| `SNOWFLAKE_DATABASE` | ✅ | Default database (e.g. `RAW`) |
| `SNOWFLAKE_SCHEMA` | ✅ | Default schema (e.g. `PIPELINE`) |
| `SNOWFLAKE_ROLE` | ☑️ | Optional role override |
| `OAUTH2_CLIENT_ID` | ☑️ | Fallback OAuth2 client ID |
| `OAUTH2_CLIENT_SECRET` | ☑️ | Fallback OAuth2 client secret |
| `JWT_SECRET` | ☑️ | Fallback JWT signing secret |
| `BASIC_AUTH_USERNAME` | ☑️ | Fallback Basic Auth username |
| `BASIC_AUTH_PASSWORD` | ☑️ | Fallback Basic Auth password |
| `SLACK_WEBHOOK_URL` | ☑️ | Slack incoming webhook for freshness alerts |

---

## Running Tests

```bash
pip install pytest pytest-cov responses

# All unit tests
pytest tests/unit/ -v --tb=short

# With coverage
pytest tests/unit/ --cov=ingestion --cov-report=term-missing
```

---

## Docker

```bash
# Build
docker build -t snowflake-api-ingester:latest .

# Run a pipeline inside the container
docker run --rm \
  -e SNOWFLAKE_ACCOUNT=myorg-myaccount \
  -e SNOWFLAKE_USER=svc_ingester \
  -e SNOWFLAKE_PASSWORD=**** \
  -e SNOWFLAKE_WAREHOUSE=INGESTION_WH \
  -e SNOWFLAKE_DATABASE=RAW \
  -e SNOWFLAKE_SCHEMA=PIPELINE \
  snowflake-api-ingester:latest \
  python -c "
from ingestion.pipeline.pipeline import IngestionPipeline
print(IngestionPipeline('docs/contracts/jsonplaceholder_posts.yaml').run())
"
```

The image uses a two-stage build: a `builder` stage compiles dependencies, and a slim `final` stage contains only the runtime.

---

## Airflow / Orchestration

`orchestration/dags/register.py` is the file to add to Airflow's `dags_folder`. At import time it calls `DagFactory`, which scans `docs/contracts/*.yaml` and creates one DAG per contract.

Each DAG:
- Uses a `schedule_interval` derived from `sla.ingestion_frequency_minutes`
- Has a single `PythonOperator` that calls `IngestionPipeline(config_path).run()`
- Has `retries=3`, `retry_delay=5min`, `email_on_failure=True`
- Is tagged with `api-ingestion` and the endpoint owner

The `ApiFreshnessSensor` can be added to any DAG to gate downstream tasks on data freshness:

```python
from orchestration.sensors.api_freshness_sensor import ApiFreshnessSensor

freshness_gate = ApiFreshnessSensor(
    task_id="check_freshness",
    endpoint_name="stripe_customers",
    database="RAW", schema="STRIPE", table="CUSTOMERS",
    threshold_minutes=480,
    poke_interval=300,
    timeout=3600,
)
```

---

## Observability

### Structured Logging

```python
from ingestion.observability import PipelineLogger

log = PipelineLogger(pipeline_name="stripe_customers", snowflake_writer=writer)
run_id = log.log_start(endpoint="stripe_customers")
log.log_success(run_id=run_id, endpoint="stripe_customers",
                records_processed=500, duration_seconds=12.4)
```

All events are emitted via `structlog` (falling back to stdlib `logging`) and persisted to `RAW.PIPELINE.RUNS`.

### Freshness Monitoring

```python
from ingestion.observability import FreshnessMonitor

monitor = FreshnessMonitor()
result = monitor.check_freshness(
    endpoint_name="stripe_customers",
    threshold_minutes=480,
    snowflake_conn=conn,
    database="RAW", schema="STRIPE", table="CUSTOMERS",
)
monitor.alert_if_stale(result, channel="#data-alerts")
```

---

## Contributing

1. Fork the repository and create a branch from `develop`.
2. Write tests for any new behaviour (place in `tests/unit/`).
3. Ensure `black --check .` and `flake8` pass with `--max-line-length=120`.
4. Open a pull request against `develop` with a clear description.

---

## License

This project is licensed under the **MIT License**.

```
MIT License

Copyright (c) 2024 Snowflake API Ingester Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```