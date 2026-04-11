variable "database_name" {
  description = "Name of the Snowflake database that will contain the schema"
  type        = string
}

variable "schema_name" {
  description = "Name of the schema to create"
  type        = string
}

variable "comment" {
  description = "Human-readable description of the schema"
  type        = string
  default     = ""
}

variable "data_retention_days" {
  description = "Snowflake Time Travel retention window in days (0–90)"
  type        = number
  default     = 7
}

variable "is_transient" {
  description = "When true, the schema is transient (no Fail-safe; lower cost for ephemeral data)"
  type        = bool
  default     = false
}

variable "loader_role" {
  description = "Role name that will receive INSERT/UPDATE/SELECT and CREATE TABLE/STAGE on this schema"
  type        = string
}

variable "reader_role" {
  description = "Role name that will receive SELECT-only access on this schema"
  type        = string
}
