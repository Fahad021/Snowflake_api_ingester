# transforms
dbt models for the staging and curated Snowflake layers.

Directory layout follows the standard dbt project structure:
- `models/staging/` — typed, flattened views over RAW tables
- `models/curated/` — business-level aggregations and SCD tables
- `tests/` — dbt generic and singular tests
