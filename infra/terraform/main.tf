terraform {
  required_version = ">= 1.5.0"

  required_providers {
    snowflake = {
      source  = "Snowflake-Labs/snowflake"
      version = "~> 0.87"
    }
  }

  # Uncomment and configure for remote state (recommended for production)
  # backend "s3" {
  #   bucket         = "my-terraform-state"
  #   key            = "snowflake-api-ingester/terraform.tfstate"
  #   region         = "us-east-1"
  #   encrypt        = true
  #   dynamodb_table = "terraform-locks"
  # }
}

provider "snowflake" {
  account   = var.snowflake_account
  username  = var.snowflake_username
  role      = var.snowflake_admin_role
  warehouse = var.snowflake_warehouse

  # Prefer private key authentication for service accounts
  private_key_path = var.snowflake_private_key_path != "" ? var.snowflake_private_key_path : null
  password         = var.snowflake_private_key_path == "" ? var.snowflake_password : null
}

# ─────────────────────────────────────────────────────────────────────────────
# RAW database
# ─────────────────────────────────────────────────────────────────────────────

resource "snowflake_database" "raw" {
  name                        = "RAW"
  comment                     = "Landing zone for all raw API ingestion data"
  data_retention_time_in_days = 7
}

# ─────────────────────────────────────────────────────────────────────────────
# Warehouses
# ─────────────────────────────────────────────────────────────────────────────

resource "snowflake_warehouse" "ingestion" {
  name           = "INGESTION_WH"
  warehouse_size = "xsmall"
  auto_suspend   = 60
  auto_resume    = true
  comment        = "Warehouse for API ingestion jobs (LOADER role)"
}

resource "snowflake_warehouse" "transform" {
  name           = "TRANSFORM_WH"
  warehouse_size = "small"
  auto_suspend   = 120
  auto_resume    = true
  comment        = "Warehouse for dbt / SQL transforms (TRANSFORMER role)"
}

resource "snowflake_warehouse" "reporting" {
  name           = "REPORTING_WH"
  warehouse_size = "xsmall"
  auto_suspend   = 60
  auto_resume    = true
  comment        = "Warehouse for BI tools (REPORTER role)"
}

# ─────────────────────────────────────────────────────────────────────────────
# Roles
# ─────────────────────────────────────────────────────────────────────────────

resource "snowflake_role" "loader" {
  name    = "LOADER"
  comment = "Owns the ingestion process; can write to RAW.* stages and tables"
}

resource "snowflake_role" "transformer" {
  name    = "TRANSFORMER"
  comment = "Can read RAW.* and write to STAGING / ANALYTICS schemas"
}

resource "snowflake_role" "reporter" {
  name    = "REPORTER"
  comment = "Read-only access to the presentation layer"
}

# Grant custom roles to SYSADMIN for administrative convenience
resource "snowflake_role_grants" "loader_to_sysadmin" {
  role_name = snowflake_role.loader.name
  roles     = ["SYSADMIN"]
}

resource "snowflake_role_grants" "transformer_to_sysadmin" {
  role_name = snowflake_role.transformer.name
  roles     = ["SYSADMIN"]
}

resource "snowflake_role_grants" "reporter_to_sysadmin" {
  role_name = snowflake_role.reporter.name
  roles     = ["SYSADMIN"]
}

# ─────────────────────────────────────────────────────────────────────────────
# Source schemas via reusable module
# ─────────────────────────────────────────────────────────────────────────────

module "stripe_schema" {
  source        = "./modules/snowflake_schema"
  database_name = snowflake_database.raw.name
  schema_name   = "STRIPE"
  comment       = "Raw data from the Stripe API"
  loader_role   = snowflake_role.loader.name
  reader_role   = snowflake_role.transformer.name
}

module "github_schema" {
  source        = "./modules/snowflake_schema"
  database_name = snowflake_database.raw.name
  schema_name   = "GITHUB"
  comment       = "Raw data from the GitHub API"
  loader_role   = snowflake_role.loader.name
  reader_role   = snowflake_role.transformer.name
}

module "jsonplaceholder_schema" {
  source        = "./modules/snowflake_schema"
  database_name = snowflake_database.raw.name
  schema_name   = "JSONPLACEHOLDER"
  comment       = "Raw data from the JSONPlaceholder demo API"
  loader_role   = snowflake_role.loader.name
  reader_role   = snowflake_role.transformer.name
}

module "pipeline_schema" {
  source        = "./modules/snowflake_schema"
  database_name = snowflake_database.raw.name
  schema_name   = "PIPELINE"
  comment       = "Pipeline run metadata, watermarks, and DLQ"
  loader_role   = snowflake_role.loader.name
  reader_role   = snowflake_role.transformer.name
}

# ─────────────────────────────────────────────────────────────────────────────
# Warehouse grants
# ─────────────────────────────────────────────────────────────────────────────

resource "snowflake_warehouse_grant" "loader_ingestion" {
  warehouse_name = snowflake_warehouse.ingestion.name
  privilege      = "USAGE"
  roles          = [snowflake_role.loader.name]
}

resource "snowflake_warehouse_grant" "transformer_transform" {
  warehouse_name = snowflake_warehouse.transform.name
  privilege      = "USAGE"
  roles          = [snowflake_role.transformer.name]
}

resource "snowflake_warehouse_grant" "reporter_reporting" {
  warehouse_name = snowflake_warehouse.reporting.name
  privilege      = "USAGE"
  roles          = [snowflake_role.reporter.name]
}
