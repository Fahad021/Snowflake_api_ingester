-- =============================================================================
-- RAW Database — full DDL for all source schemas
-- Run as SYSADMIN (or a role with CREATE DATABASE / CREATE SCHEMA privileges)
-- =============================================================================

-- ─────────────────────────────────────────────────────────────────────────────
-- Database
-- ─────────────────────────────────────────────────────────────────────────────
CREATE DATABASE IF NOT EXISTS RAW
    DATA_RETENTION_TIME_IN_DAYS = 7
    COMMENT = 'Landing zone for all raw API ingestion data';

-- ─────────────────────────────────────────────────────────────────────────────
-- STRIPE schema
-- ─────────────────────────────────────────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS RAW.STRIPE
    DATA_RETENTION_TIME_IN_DAYS = 7
    COMMENT = 'Raw data ingested from the Stripe API';

CREATE TABLE IF NOT EXISTS RAW.STRIPE.CUSTOMERS (
    -- Business columns (from API response)
    ID               VARCHAR     NOT NULL COMMENT 'Stripe customer ID (cus_...)',
    OBJECT           VARCHAR     NOT NULL COMMENT 'Always "customer"',
    EMAIL            VARCHAR             COMMENT 'Customer email address (PII)',
    NAME             VARCHAR             COMMENT 'Customer full name (PII)',
    CREATED          NUMBER      NOT NULL COMMENT 'Unix timestamp of customer creation',
    CURRENCY         VARCHAR             COMMENT 'Default currency for the customer',
    METADATA         VARIANT             COMMENT 'Arbitrary key-value metadata',
    LIVEMODE         BOOLEAN     NOT NULL COMMENT 'True if live mode',

    -- Metadata columns
    _INGESTED_AT     TIMESTAMP_NTZ NOT NULL COMMENT 'UTC timestamp when the row was written',
    _SOURCE_ENDPOINT VARCHAR       NOT NULL COMMENT 'Endpoint name from the data contract',
    _BATCH_ID        VARCHAR       NOT NULL COMMENT 'Unique identifier for the ingestion batch'
)
COMMENT = 'Stripe customer records ingested from /v1/customers';

-- Internal stage for bulk loading
CREATE STAGE IF NOT EXISTS RAW.STRIPE.CUSTOMERS_STAGE
    FILE_FORMAT = (TYPE = JSON STRIP_OUTER_ARRAY = FALSE)
    COMMENT = 'Internal stage for Stripe customer NDJSON files';

-- ─────────────────────────────────────────────────────────────────────────────
-- GITHUB schema
-- ─────────────────────────────────────────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS RAW.GITHUB
    DATA_RETENTION_TIME_IN_DAYS = 7
    COMMENT = 'Raw data ingested from the GitHub API';

CREATE TABLE IF NOT EXISTS RAW.GITHUB.PUBLIC_EVENTS (
    -- Business columns
    ID         VARCHAR  NOT NULL COMMENT 'Unique GitHub event identifier',
    TYPE       VARCHAR  NOT NULL COMMENT 'Event type (PushEvent, PullRequestEvent, …)',
    ACTOR      VARIANT  NOT NULL COMMENT 'User who triggered the event',
    REPO       VARIANT  NOT NULL COMMENT 'Repository the event occurred in',
    PAYLOAD    VARIANT           COMMENT 'Event-specific payload (varies by type)',
    PUBLIC     BOOLEAN  NOT NULL COMMENT 'Whether the event is public',
    CREATED_AT TIMESTAMP_NTZ NOT NULL COMMENT 'ISO 8601 timestamp of the event',

    -- Metadata columns
    _INGESTED_AT     TIMESTAMP_NTZ NOT NULL,
    _SOURCE_ENDPOINT VARCHAR       NOT NULL,
    _BATCH_ID        VARCHAR       NOT NULL
)
COMMENT = 'GitHub public events ingested from GET /events';

CREATE STAGE IF NOT EXISTS RAW.GITHUB.GITHUB_EVENTS_STAGE
    FILE_FORMAT = (TYPE = JSON STRIP_OUTER_ARRAY = FALSE)
    COMMENT = 'Internal stage for GitHub events NDJSON files';

-- ─────────────────────────────────────────────────────────────────────────────
-- JSONPLACEHOLDER schema
-- ─────────────────────────────────────────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS RAW.JSONPLACEHOLDER
    DATA_RETENTION_TIME_IN_DAYS = 7
    COMMENT = 'Raw data ingested from JSONPlaceholder (sample/demo source)';

CREATE TABLE IF NOT EXISTS RAW.JSONPLACEHOLDER.POSTS (
    -- Business columns
    ID      NUMBER  NOT NULL COMMENT 'Unique post identifier',
    USERID  NUMBER  NOT NULL COMMENT 'ID of the user who created the post',
    TITLE   VARCHAR NOT NULL COMMENT 'Title of the post',
    BODY    VARCHAR          COMMENT 'Body text of the post',

    -- Metadata columns
    _INGESTED_AT     TIMESTAMP_NTZ NOT NULL,
    _SOURCE_ENDPOINT VARCHAR       NOT NULL,
    _BATCH_ID        VARCHAR       NOT NULL
)
COMMENT = 'JSONPlaceholder posts ingested from GET /posts';

CREATE STAGE IF NOT EXISTS RAW.JSONPLACEHOLDER.POSTS_STAGE
    FILE_FORMAT = (TYPE = JSON STRIP_OUTER_ARRAY = FALSE)
    COMMENT = 'Internal stage for JSONPlaceholder posts NDJSON files';

-- ─────────────────────────────────────────────────────────────────────────────
-- PIPELINE schema — operational metadata
-- ─────────────────────────────────────────────────────────────────────────────
CREATE SCHEMA IF NOT EXISTS RAW.PIPELINE
    DATA_RETENTION_TIME_IN_DAYS = 30
    COMMENT = 'Pipeline run tracking and watermarks';

CREATE TABLE IF NOT EXISTS RAW.PIPELINE.RUNS (
    RUN_ID           VARCHAR       NOT NULL COMMENT 'UUID for this pipeline run',
    ENDPOINT_NAME    VARCHAR       NOT NULL COMMENT 'Endpoint name from the data contract',
    STARTED_AT       TIMESTAMP_NTZ NOT NULL COMMENT 'UTC start time of the pipeline run',
    COMPLETED_AT     TIMESTAMP_NTZ          COMMENT 'UTC end time (NULL if still running)',
    STATUS           VARCHAR       NOT NULL COMMENT 'running | success | failed | partial',
    ROWS_INGESTED    NUMBER        NOT NULL DEFAULT 0,
    PAGES_FETCHED    NUMBER        NOT NULL DEFAULT 0,
    BATCH_ID         VARCHAR       NOT NULL,
    MAX_WATERMARK    VARIANT                COMMENT 'Highest watermark value seen this run',
    ERROR_MESSAGE    VARCHAR                COMMENT 'Error detail if status = failed',
    CREATED_AT       TIMESTAMP_NTZ NOT NULL DEFAULT CURRENT_TIMESTAMP()
)
COMMENT = 'One row per pipeline execution; used for idempotency and watermarks';

CREATE TABLE IF NOT EXISTS RAW.PIPELINE.DLQ (
    DLQ_ID           VARCHAR       NOT NULL DEFAULT UUID_STRING(),
    ENDPOINT_NAME    VARCHAR       NOT NULL,
    BATCH_ID         VARCHAR       NOT NULL,
    RECORD           VARIANT       NOT NULL COMMENT 'The failed record payload',
    ERROR_TYPE       VARCHAR       NOT NULL,
    ERROR_MESSAGE    VARCHAR       NOT NULL,
    CONTEXT          VARIANT                COMMENT 'Additional debugging context',
    CREATED_AT       TIMESTAMP_NTZ NOT NULL DEFAULT CURRENT_TIMESTAMP(),
    REPLAYED_AT      TIMESTAMP_NTZ          COMMENT 'NULL until successfully replayed'
)
COMMENT = 'Dead-letter queue for records that failed to ingest';
