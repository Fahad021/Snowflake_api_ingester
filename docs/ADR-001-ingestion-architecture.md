# ADR-001: Snowflake API Ingestion Architecture

**Status:** Accepted  
**Date:** 2026-04-11  
**Deciders:** Engineering Team

---

## Context

We need to ingest data from a diverse set of REST API endpoints into Snowflake. The solution must support multiple authentication methods, pagination strategies, and high data volumes while maintaining reliability, observability, and ease of onboarding new endpoints.

---

## Decision

We will build a custom Python-based ingestion framework with the following components:

### 1. Source Endpoint Inventory

All endpoints are catalogued in YAML contract files under `docs/contracts/`. Each contract captures:
- Endpoint URL and HTTP method
- Authentication method and required secrets
- Pagination strategy
- Expected payload schema
- SLA and rate limits
- Ingestion strategy (incremental vs. full-refresh)

### 2. Target Snowflake Schema Strategy

Three-layer Snowflake schema:

| Layer | Database | Purpose |
|-------|----------|---------|
| **Raw** | `RAW` | One table per endpoint. All columns stored as `VARIANT` or typed strings, plus metadata columns: `_ingested_at`, `_source_endpoint`, `_batch_id` |
| **Staging** | `STAGING` | Light transformations via dbt: flattening, typing, deduplication |
| **Curated** | `CURATED` | Business-ready models, aggregations, and conformed dimensions |

### 3. Tool Selection

| Concern | Tool | Rationale |
|---------|------|-----------|
| Ingestion framework | Custom Python | Full control over auth, retry, pagination |
| HTTP client | `httpx` / `requests` | Mature, well-tested, async support |
| Snowflake connectivity | `snowflake-connector-python` / Snowpark | Bulk COPY INTO for throughput |
| Orchestration | Apache Airflow | DAG-as-code, dynamic DAG generation, broad community |
| Transformation | dbt Core | SQL-first, version-controlled models, lineage |
| Infrastructure | Terraform | Idempotent Snowflake provisioning (databases, warehouses, RBAC) |
| Secret management | AWS Secrets Manager / HashiCorp Vault | Centralized rotation; no hardcoded credentials |
| CI/CD | GitHub Actions | Native to the repo; lint → test → Docker build → deploy |
| Containerization | Docker (multi-stage build) | Consistent environments across dev/staging/prod |

### 4. Authentication Strategy

A centralized `AuthHandler` class will support:
- **API Key** (header or query param)
- **Basic Auth** (username/password)
- **OAuth2** (client credentials and authorization code flows)
- **JWT** (HS256/RS256 with configurable expiry)

Secrets are never hardcoded; they are fetched at runtime from the secret manager.

### 5. Pagination Strategy

A `PaginationHandler` class will support:
- **Cursor-based** (`next_cursor` / `after` token in response)
- **Offset/Limit** (numeric page tracking)
- **Link Header** (RFC 5988 `Link: <url>; rel="next"`)

### 6. Retry / Backoff

The HTTP client will implement:
- Exponential backoff with jitter
- Configurable max retries (default: 5)
- Retry on: `429 Too Many Requests`, `5xx Server Errors`, network timeouts
- Circuit breaker to avoid hammering degraded endpoints

### 7. Incremental vs. Full-Refresh

Per-endpoint strategy documented in the contract YAML:
- **Incremental**: watermark column (`updated_at`) tracked in Snowflake metadata table
- **Full-refresh**: snapshot loaded with deduplication on natural key
- **CDC**: where supported by the source API

### 8. Observability

- Pipeline run logs written to `MONITORING.PIPELINE_RUNS` table
- Schema drift detected by comparing live response to contract; alerts via Slack/PagerDuty
- Dead Letter Queue: failed records written to `RAW.DLQ` with error message and raw payload
- Freshness monitoring: alert if no new data within expected SLA window

---

## Consequences

**Positive:**
- New endpoints onboarded via config-only change (no code required)
- Full audit trail of every ingestion run
- Clear separation of concerns across raw / staging / curated layers
- Infrastructure is version-controlled and reproducible

**Negative / Trade-offs:**
- Custom framework requires maintenance (vs. managed tools like Fivetran)
- Initial build investment is higher than off-the-shelf connectors
- Team must be proficient in Airflow, dbt, Terraform, and Snowflake

---

## Alternatives Considered

| Option | Pros | Cons |
|--------|------|------|
| **Fivetran** | Zero maintenance, 300+ connectors | Expensive at scale; limited customisation |
| **Airbyte** | Open-source, large connector library | Operational overhead; connector quality varies |
| **Singer (taps/targets)** | Open standard | Less active community; limited enterprise support |
| **Custom Python (chosen)** | Full control, no vendor lock-in | Higher upfront effort |
