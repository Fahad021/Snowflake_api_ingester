# =============================================================================
# Snowflake Schema Module
# Creates a schema inside an existing database and grants the appropriate
# privileges to the LOADER (write) and READER (select) roles.
# =============================================================================

terraform {
  required_providers {
    snowflake = {
      source  = "Snowflake-Labs/snowflake"
      version = "~> 0.87"
    }
  }
}

resource "snowflake_schema" "this" {
  database            = var.database_name
  name                = var.schema_name
  comment             = var.comment
  data_retention_days = var.data_retention_days
  is_transient        = var.is_transient
}

# ─── LOADER role — full write access ────────────────────────────────────────

resource "snowflake_schema_grant" "loader_usage" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "USAGE"
  roles         = [var.loader_role]
}

resource "snowflake_schema_grant" "loader_create_table" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "CREATE TABLE"
  roles         = [var.loader_role]
}

resource "snowflake_schema_grant" "loader_create_stage" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "CREATE STAGE"
  roles         = [var.loader_role]
}

resource "snowflake_table_grant" "loader_insert" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "INSERT"
  roles         = [var.loader_role]
  on_future     = true
}

resource "snowflake_table_grant" "loader_update" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "UPDATE"
  roles         = [var.loader_role]
  on_future     = true
}

resource "snowflake_table_grant" "loader_select" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "SELECT"
  roles         = [var.loader_role]
  on_future     = true
}

resource "snowflake_stage_grant" "loader_read_write" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "READ"
  roles         = [var.loader_role]
  on_future     = true
}

# ─── READER role — select-only ────────────────────────────────────────────

resource "snowflake_schema_grant" "reader_usage" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "USAGE"
  roles         = [var.reader_role]
}

resource "snowflake_table_grant" "reader_select" {
  database_name = var.database_name
  schema_name   = snowflake_schema.this.name
  privilege     = "SELECT"
  roles         = [var.reader_role]
  on_future     = true
}
