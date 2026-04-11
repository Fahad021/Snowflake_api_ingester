# PII Data Masking & Compliance

This document describes the PII fields identified in the current endpoint contracts, the Snowflake dynamic data masking policies applied to protect them, and the GDPR/CCPA compliance procedures.

---

## 1. PII Fields in Current Contracts

The following fields are flagged with `pii: true` in their YAML data contracts and contain personally identifiable information:

| Endpoint Contract | Table | Column | Type | PII Category |
|-------------------|-------|--------|------|--------------|
| `stripe_customers.yaml` | `RAW.STRIPE.CUSTOMERS` | `EMAIL` | `VARCHAR` | Contact information |
| `stripe_customers.yaml` | `RAW.STRIPE.CUSTOMERS` | `NAME` | `VARCHAR` | Full name |

Additional fields that may indirectly identify individuals:

| Endpoint Contract | Table | Column | Notes |
|-------------------|-------|--------|-------|
| `stripe_customers.yaml` | `RAW.STRIPE.CUSTOMERS` | `METADATA` | May contain user-supplied PII in key-value pairs |

---

## 2. Snowflake Dynamic Data Masking Policies

[Dynamic Data Masking](https://docs.snowflake.com/en/user-guide/security-column-ddm-intro.html) allows role-based access to raw vs. masked column values without altering the underlying data.

### 2.1 Email Masking Policy

```sql
-- Mask email addresses: show only the domain for non-PII-privileged roles
CREATE OR REPLACE MASKING POLICY raw.policy.mask_email
AS (val STRING) RETURNS STRING ->
  CASE
    WHEN CURRENT_ROLE() IN ('PII_VIEWER', 'DATA_ENGINEER_ADMIN', 'SYSADMIN')
      THEN val
    ELSE
      REGEXP_REPLACE(val, '^[^@]+', '****')
  END;

-- Apply to the CUSTOMERS table
ALTER TABLE raw.stripe.customers
  MODIFY COLUMN email
  SET MASKING POLICY raw.policy.mask_email;
```

**Result for unprivileged roles:** `john.doe@example.com` → `****@example.com`

### 2.2 Name Masking Policy

```sql
-- Mask full names: show only first initial + last name for non-privileged roles
CREATE OR REPLACE MASKING POLICY raw.policy.mask_name
AS (val STRING) RETURNS STRING ->
  CASE
    WHEN CURRENT_ROLE() IN ('PII_VIEWER', 'DATA_ENGINEER_ADMIN', 'SYSADMIN')
      THEN val
    ELSE
      CASE
        WHEN val IS NULL THEN NULL
        ELSE CONCAT(LEFT(val, 1), '**** ', SPLIT_PART(val, ' ', -1))
      END
  END;

-- Apply to the CUSTOMERS table
ALTER TABLE raw.stripe.customers
  MODIFY COLUMN name
  SET MASKING POLICY raw.policy.mask_name;
```

**Result for unprivileged roles:** `Jane Smith` → `J**** Smith`

### 2.3 Metadata (VARIANT) Masking Policy

```sql
-- Mask VARIANT columns containing potential PII by returning NULL for non-privileged roles
CREATE OR REPLACE MASKING POLICY raw.policy.mask_variant_pii
AS (val VARIANT) RETURNS VARIANT ->
  CASE
    WHEN CURRENT_ROLE() IN ('PII_VIEWER', 'DATA_ENGINEER_ADMIN', 'SYSADMIN')
      THEN val
    ELSE NULL
  END;

ALTER TABLE raw.stripe.customers
  MODIFY COLUMN metadata
  SET MASKING POLICY raw.policy.mask_variant_pii;
```

---

## 3. Column-Level Security Setup

### 3.1 Role Hierarchy

```sql
-- Create PII access roles
CREATE ROLE IF NOT EXISTS PII_VIEWER
  COMMENT = 'Can see unmasked PII fields in RAW layer';

CREATE ROLE IF NOT EXISTS DATA_ANALYST
  COMMENT = 'Sees masked PII only; can query staging and mart layers';

-- Grant PII_VIEWER to privileged users only
GRANT ROLE PII_VIEWER TO ROLE DATA_ENGINEER_ADMIN;
GRANT ROLE PII_VIEWER TO ROLE SYSADMIN;

-- DATA_ANALYST sees masked data only
GRANT SELECT ON ALL TABLES IN SCHEMA RAW.STRIPE TO ROLE DATA_ANALYST;
-- PII_VIEWER inherits DATA_ANALYST
GRANT ROLE DATA_ANALYST TO ROLE PII_VIEWER;
```

### 3.2 Verify Masking is Applied

```sql
-- As a DATA_ANALYST (should see masked email)
USE ROLE DATA_ANALYST;
SELECT email FROM raw.stripe.customers LIMIT 5;
-- Expected: ****@example.com

-- As PII_VIEWER (should see plaintext)
USE ROLE PII_VIEWER;
SELECT email FROM raw.stripe.customers LIMIT 5;
-- Expected: john.doe@example.com
```

### 3.3 Audit Policy Application

```sql
-- List all masking policies
SHOW MASKING POLICIES IN SCHEMA RAW.POLICY;

-- Show which columns have policies applied
SELECT *
FROM table(information_schema.policy_references(ref_entity_name => 'RAW.STRIPE.CUSTOMERS'));
```

---

## 4. GDPR / CCPA Data Handling Notes

### 4.1 Data Minimisation

- Only fields declared in the contract YAML's `schema.fields` section are loaded into Snowflake.
- The `_ingested_at`, `_source_endpoint`, and `_batch_id` metadata columns are system-generated and contain no PII.
- PII fields must be explicitly marked `pii: true` in the contract to trigger downstream masking.

### 4.2 Data Retention

Snowflake tables should have retention policies aligned with the legal basis for processing:

```sql
-- Set Time Travel retention to 7 days for PII tables (reduce exposure window)
ALTER TABLE raw.stripe.customers
  SET DATA_RETENTION_TIME_IN_DAYS = 7;

-- Use Snowflake Fail-safe (14 days, non-configurable) as last resort only
```

### 4.3 Data Transfers

- All connections to Snowflake use TLS 1.2+ (enforced by default).
- Cross-region data transfers should be avoided unless legally permitted under the originating jurisdiction.
- For EU customers, deploy Snowflake in an EU region (e.g. `eu-central-1`) to maintain GDPR data residency.

### 4.4 Data Classification Tags

Apply Snowflake [Object Tags](https://docs.snowflake.com/en/user-guide/object-tagging.html) to track PII column lineage:

```sql
-- Create tags
CREATE TAG IF NOT EXISTS raw.tags.pii_category ALLOWED_VALUES 'email', 'name', 'phone', 'address';
CREATE TAG IF NOT EXISTS raw.tags.gdpr_basis ALLOWED_VALUES 'consent', 'contract', 'legitimate_interest';

-- Apply to columns
ALTER TABLE raw.stripe.customers
  MODIFY COLUMN email SET TAG raw.tags.pii_category = 'email',
                              raw.tags.gdpr_basis = 'contract';

ALTER TABLE raw.stripe.customers
  MODIFY COLUMN name SET TAG raw.tags.pii_category = 'name',
                             raw.tags.gdpr_basis = 'contract';

-- Query all tagged PII columns across the account
SELECT *
FROM snowflake.account_usage.tag_references
WHERE tag_name IN ('PII_CATEGORY', 'GDPR_BASIS');
```

---

## 5. Right to Erasure (DELETE) Procedure

Under GDPR Article 17 and CCPA § 1798.105, data subjects may request deletion of their personal data.

### 5.1 Process

1. **Receive verified erasure request** (ID verification is the responsibility of the upstream application).
2. **Identify all tables** containing the subject's data using the tag registry:
   ```sql
   SELECT table_name, column_name
   FROM snowflake.account_usage.tag_references
   WHERE tag_name = 'PII_CATEGORY';
   ```
3. **Delete the records** in the RAW layer and all downstream layers:
   ```sql
   -- Example: delete a Stripe customer by ID
   DELETE FROM raw.stripe.customers
   WHERE id = 'cus_SUBJECT_ID';

   -- Repeat for any staging / mart tables derived from RAW
   DELETE FROM staging.stripe.customers WHERE id = 'cus_SUBJECT_ID';
   ```
4. **Purge Time Travel history** (requires Snowflake ACCOUNTADMIN):
   ```sql
   -- Drop and recreate the table to purge Time Travel for a specific customer
   -- is not directly supported; use Snowflake Data Clean Room or
   -- clone the table excluding the subject, then swap.
   CREATE OR REPLACE TABLE raw.stripe.customers_purged AS
     SELECT * FROM raw.stripe.customers WHERE id != 'cus_SUBJECT_ID';

   ALTER TABLE raw.stripe.customers SWAP WITH raw.stripe.customers_purged;
   DROP TABLE raw.stripe.customers_purged;
   ```
5. **Log the erasure** in a compliance audit table:
   ```sql
   INSERT INTO raw.compliance.erasure_log
     (request_id, subject_identifier, tables_affected, erased_at, erased_by)
   VALUES
     ('REQ-2024-001', 'cus_SUBJECT_ID', ARRAY_CONSTRUCT('RAW.STRIPE.CUSTOMERS'), CURRENT_TIMESTAMP(), CURRENT_USER());
   ```
6. **Confirm completion** to the data subject within the legally mandated window (30 days under GDPR; 45 days under CCPA).

### 5.2 DLQ Purge

Check the Dead Letter Queue for any records belonging to the data subject:

```sql
-- Snowflake DLQ backend
DELETE FROM raw.pipeline.dlq
WHERE PARSE_JSON(record):id::STRING = 'cus_SUBJECT_ID'
  AND endpoint_name = 'stripe_customers';
```

For file-backed DLQs, search and redact the JSONL files:
```bash
# Remove lines containing the subject ID from the DLQ file
grep -v '"id": "cus_SUBJECT_ID"' dlq/stripe_customers.jsonl \
  > dlq/stripe_customers.jsonl.tmp
mv dlq/stripe_customers.jsonl.tmp dlq/stripe_customers.jsonl
```

---

## 6. References

- [Snowflake Dynamic Data Masking](https://docs.snowflake.com/en/user-guide/security-column-ddm-intro.html)
- [Snowflake Column-Level Security](https://docs.snowflake.com/en/user-guide/security-column-intro.html)
- [GDPR Article 17 — Right to Erasure](https://gdpr-info.eu/art-17-gdpr/)
- [CCPA § 1798.105 — Right to Delete](https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?sectionNum=1798.105.&lawCode=CIV)
