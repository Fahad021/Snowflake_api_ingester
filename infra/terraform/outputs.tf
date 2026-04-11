output "raw_database_name" {
  description = "Name of the RAW Snowflake database"
  value       = snowflake_database.raw.name
}

output "ingestion_warehouse_name" {
  description = "Name of the warehouse used by the ingestion pipeline"
  value       = snowflake_warehouse.ingestion.name
}

output "transform_warehouse_name" {
  description = "Name of the warehouse used by dbt / SQL transforms"
  value       = snowflake_warehouse.transform.name
}

output "reporting_warehouse_name" {
  description = "Name of the warehouse used by BI / reporting tools"
  value       = snowflake_warehouse.reporting.name
}

output "loader_role_name" {
  description = "Name of the LOADER role (used by the ingestion service account)"
  value       = snowflake_role.loader.name
}

output "transformer_role_name" {
  description = "Name of the TRANSFORMER role (used by dbt service account)"
  value       = snowflake_role.transformer.name
}

output "reporter_role_name" {
  description = "Name of the REPORTER role (used by BI tools)"
  value       = snowflake_role.reporter.name
}

output "stripe_schema" {
  description = "Fully-qualified name of the STRIPE schema"
  value       = module.stripe_schema.fully_qualified_name
}

output "github_schema" {
  description = "Fully-qualified name of the GITHUB schema"
  value       = module.github_schema.fully_qualified_name
}

output "jsonplaceholder_schema" {
  description = "Fully-qualified name of the JSONPLACEHOLDER schema"
  value       = module.jsonplaceholder_schema.fully_qualified_name
}

output "pipeline_schema" {
  description = "Fully-qualified name of the PIPELINE metadata schema"
  value       = module.pipeline_schema.fully_qualified_name
}
