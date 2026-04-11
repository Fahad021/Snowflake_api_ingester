# ingestion
Core modules for the Snowflake API Ingester pipeline:

- `auth.py` — centralised authentication handler (OAuth2, API Key, Basic, JWT)
- `http_client.py` — HTTP client with retry / exponential backoff
- `pagination.py` — pagination handler (cursor, offset, link-header)
- `writer.py` — Snowflake writer (bulk PUT + COPY INTO)
- `pipeline.py` — orchestration entry-point that ties all modules together
