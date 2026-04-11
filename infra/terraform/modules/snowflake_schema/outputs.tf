output "schema_name" {
  description = "Name of the created schema"
  value       = snowflake_schema.this.name
}

output "fully_qualified_name" {
  description = "Fully-qualified schema name (DATABASE.SCHEMA)"
  value       = "${var.database_name}.${snowflake_schema.this.name}"
}
