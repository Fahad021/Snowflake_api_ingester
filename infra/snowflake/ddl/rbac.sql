-- =============================================================================
-- RBAC — Roles, Warehouses, and Privilege Grants
-- Run as SECURITYADMIN (role grants) and SYSADMIN (warehouse grants)
-- =============================================================================

-- ─────────────────────────────────────────────────────────────────────────────
-- Custom roles
-- ─────────────────────────────────────────────────────────────────────────────
USE ROLE SECURITYADMIN;

CREATE ROLE IF NOT EXISTS LOADER
    COMMENT = 'Owns the ingestion process: can write to RAW.* stages and tables';

CREATE ROLE IF NOT EXISTS TRANSFORMER
    COMMENT = 'Can read RAW.* and write to STAGING / ANALYTICS schemas';

CREATE ROLE IF NOT EXISTS REPORTER
    COMMENT = 'Read-only access to ANALYTICS / final presentation layer';

-- Role hierarchy: SYSADMIN inherits all custom roles for admin convenience
GRANT ROLE LOADER      TO ROLE SYSADMIN;
GRANT ROLE TRANSFORMER TO ROLE SYSADMIN;
GRANT ROLE REPORTER    TO ROLE SYSADMIN;

-- ─────────────────────────────────────────────────────────────────────────────
-- Warehouses
-- ─────────────────────────────────────────────────────────────────────────────
USE ROLE SYSADMIN;

CREATE WAREHOUSE IF NOT EXISTS INGESTION_WH
    WAREHOUSE_SIZE = XSMALL
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE
    COMMENT = 'Used exclusively by the LOADER role for API ingestion jobs';

CREATE WAREHOUSE IF NOT EXISTS TRANSFORM_WH
    WAREHOUSE_SIZE = SMALL
    AUTO_SUSPEND = 120
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE
    COMMENT = 'Used by the TRANSFORMER role (dbt / SQL transforms)';

CREATE WAREHOUSE IF NOT EXISTS REPORTING_WH
    WAREHOUSE_SIZE = XSMALL
    AUTO_SUSPEND = 60
    AUTO_RESUME = TRUE
    INITIALLY_SUSPENDED = TRUE
    COMMENT = 'Used by BI tools and the REPORTER role';

-- ─────────────────────────────────────────────────────────────────────────────
-- LOADER role grants
-- ─────────────────────────────────────────────────────────────────────────────
USE ROLE SECURITYADMIN;

-- Warehouse usage
GRANT USAGE ON WAREHOUSE INGESTION_WH TO ROLE LOADER;

-- Database
GRANT USAGE ON DATABASE RAW TO ROLE LOADER;

-- Schemas — LOADER needs full write access to all raw schemas
GRANT USAGE, CREATE TABLE, CREATE STAGE, CREATE FILE FORMAT
    ON SCHEMA RAW.STRIPE          TO ROLE LOADER;
GRANT USAGE, CREATE TABLE, CREATE STAGE, CREATE FILE FORMAT
    ON SCHEMA RAW.GITHUB          TO ROLE LOADER;
GRANT USAGE, CREATE TABLE, CREATE STAGE, CREATE FILE FORMAT
    ON SCHEMA RAW.JSONPLACEHOLDER TO ROLE LOADER;
GRANT USAGE, CREATE TABLE, CREATE STAGE
    ON SCHEMA RAW.PIPELINE        TO ROLE LOADER;

-- Tables — INSERT + SELECT (needed for upserts and watermark reads)
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA RAW.STRIPE          TO ROLE LOADER;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA RAW.GITHUB          TO ROLE LOADER;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA RAW.JSONPLACEHOLDER TO ROLE LOADER;
GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA RAW.PIPELINE        TO ROLE LOADER;

-- Future tables automatically inherit the grants
GRANT SELECT, INSERT, UPDATE ON FUTURE TABLES IN SCHEMA RAW.STRIPE          TO ROLE LOADER;
GRANT SELECT, INSERT, UPDATE ON FUTURE TABLES IN SCHEMA RAW.GITHUB          TO ROLE LOADER;
GRANT SELECT, INSERT, UPDATE ON FUTURE TABLES IN SCHEMA RAW.JSONPLACEHOLDER TO ROLE LOADER;
GRANT SELECT, INSERT, UPDATE ON FUTURE TABLES IN SCHEMA RAW.PIPELINE        TO ROLE LOADER;

-- Stages
GRANT READ, WRITE ON ALL STAGES IN SCHEMA RAW.STRIPE          TO ROLE LOADER;
GRANT READ, WRITE ON ALL STAGES IN SCHEMA RAW.GITHUB          TO ROLE LOADER;
GRANT READ, WRITE ON ALL STAGES IN SCHEMA RAW.JSONPLACEHOLDER TO ROLE LOADER;

GRANT READ, WRITE ON FUTURE STAGES IN SCHEMA RAW.STRIPE          TO ROLE LOADER;
GRANT READ, WRITE ON FUTURE STAGES IN SCHEMA RAW.GITHUB          TO ROLE LOADER;
GRANT READ, WRITE ON FUTURE STAGES IN SCHEMA RAW.JSONPLACEHOLDER TO ROLE LOADER;

-- ─────────────────────────────────────────────────────────────────────────────
-- TRANSFORMER role grants
-- ─────────────────────────────────────────────────────────────────────────────

-- Warehouse
GRANT USAGE ON WAREHOUSE TRANSFORM_WH TO ROLE TRANSFORMER;

-- RAW database — read-only
GRANT USAGE ON DATABASE RAW TO ROLE TRANSFORMER;
GRANT USAGE ON ALL SCHEMAS IN DATABASE RAW TO ROLE TRANSFORMER;
GRANT SELECT ON ALL TABLES IN DATABASE RAW TO ROLE TRANSFORMER;
GRANT SELECT ON FUTURE TABLES IN DATABASE RAW TO ROLE TRANSFORMER;

-- ─────────────────────────────────────────────────────────────────────────────
-- REPORTER role grants
-- ─────────────────────────────────────────────────────────────────────────────

-- Warehouse
GRANT USAGE ON WAREHOUSE REPORTING_WH TO ROLE REPORTER;

-- RAW database — no direct access (reporters should use presentation schemas)
-- Uncomment if direct RAW access is required:
-- GRANT USAGE ON DATABASE RAW TO ROLE REPORTER;
-- GRANT SELECT ON ALL TABLES IN DATABASE RAW TO ROLE REPORTER;

-- ─────────────────────────────────────────────────────────────────────────────
-- Service accounts (users) — associate to roles
-- These are template statements; replace placeholders with real usernames.
-- ─────────────────────────────────────────────────────────────────────────────

-- GRANT ROLE LOADER      TO USER svc_loader_prod;
-- GRANT ROLE TRANSFORMER TO USER svc_dbt_prod;
-- GRANT ROLE REPORTER    TO USER svc_bi_tool;
