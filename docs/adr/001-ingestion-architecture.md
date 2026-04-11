# ADR-001: Snowflake API Ingestion Architecture

**Status:** Accepted  
**Date:** 2026-04-10  
**Authors:** Engineering Team

---

## Context

We need to reliably ingest data from a catalogue of REST API endpoints into Snowflake for downstream analytics. The system must support:

- Multiple auth patterns (OAuth2, API Key, Basic Auth, JWT)
- Diverse pagination styles (cursor, offset/limit, Link-header)
- Incremental and full-refresh load strategies
- Schema drift detection and dead-letter queuing
- A config-driven model where new endpoints require no code changes

---

## Decision

### 1. Snowflake Schema Strategy

We adopt a three-layer Snowflake schema:

| Layer | Database | Purpose |
|-------|----------|---------|
| Raw | `RAW` | Exact API payload stored as `VARIANT`; immutable; `_ingested_at`, `_source_endpoint`, `_batch_id` metadata |
| Staging | `STAGING` | Typed, flattened, deduplicated views/tables built by dbt |
| Curated | `CURATED` | Business-level models, aggregations, and SCD tables |

Rationale: landing raw data as `VARIANT` decouples ingestion from schema evolution. Downstream consumers are isolated from API changes via the staging layer.

### 2. Orchestration: Apache Airflow

**Selected:** Apache Airflow (self-hosted on Kubernetes via Helm)  
**Rejected alternatives:**

| Tool | Reason rejected |
|------|----------------|
| Prefect | Smaller community; less enterprise adoption at current scale |
| Dagster | Steeper learning curve; higher ops overhead for MVP |
| Fivetran | Vendor lock-in; cannot customise auth/pagination edge cases |

DAGs are generated dynamically from endpoint YAML contracts at Airflow startup, so onboarding a new source requires only a new YAML file.

### 3. Auth Handler

A single `ingestion/auth.py` module supports:
- **OAuth2** (client-credentials and authorization-code flows)
- **API Key** (header or query-param)
- **Basic Auth** (base64 username:password)
- **JWT** (HS256/RS256; auto-refresh on expiry)

Secrets are stored in **AWS Secrets Manager** (or HashiCorp Vault for on-prem). No credentials are hard-coded or committed to source control.

### 4. HTTP Client

`ingestion/http_client.py` wraps `requests` (or `httpx` for async) with:
- Exponential backoff with jitter (max 5 retries) for 429 and 5xx responses
- Configurable connect/read timeouts
- Connection pooling via `requests.Session`

### 5. Pagination Handler

`ingestion/pagination.py` supports three patterns detected automatically from endpoint config:

| Pattern | Detection |
|---------|-----------|
| Cursor | `pagination.type: cursor` in contract YAML |
| Offset/Limit | `pagination.type: offset` |
| Link-header | `pagination.type: link_header` |

### 6. Incremental Strategy

Each endpoint declares its strategy in its YAML contract:

| Strategy | Use case |
|----------|---------|
| `watermark` | API supports `updated_at` or similar filter |
| `cdc` | CDC events available (Kafka/Kinesis) |
| `full_snapshot` | No incremental filter; full pull with server-side dedup on `_batch_id` |

### 7. Schema Drift Detection

On each run, the fetched response schema is compared against the baseline stored in `docs/contracts/<endpoint>.yaml`. Drift triggers:
1. A Slack/PagerDuty alert
2. Pipeline halt (configurable to warn-only per endpoint)
3. Record written to `RAW.SCHEMA_DRIFT_LOG`

### 8. Dead Letter Queue

Failed records are written to `RAW.DLQ` with columns: `endpoint`, `batch_id`, `payload` (VARIANT), `error_message`, `failed_at`. A separate Airflow DAG handles DLQ replay.

### 9. RBAC

| Role | Privileges |
|------|-----------|
| `INGESTION_SVC` | INSERT on RAW tables; usage on ingestion warehouse |
| `TRANSFORM_SVC` | SELECT on RAW; INSERT/UPDATE on STAGING |
| `ANALYST_READ` | SELECT on CURATED |
| `ADMIN` | Full DDL; used only for provisioning |

`ACCOUNTADMIN` is never used by pipelines.

---

## Consequences

- New endpoint onboarding is config-only (YAML + optional secret in Secrets Manager)
- Raw layer serves as audit log; can replay any historical batch
- Schema drift stops bad data from silently corrupting downstream models
- Three-layer strategy adds dbt dependency; team must be trained on dbt
