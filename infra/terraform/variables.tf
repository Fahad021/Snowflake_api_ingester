variable "snowflake_account" {
  description = "Snowflake account identifier (e.g. xy12345.us-east-1)"
  type        = string
}

variable "snowflake_username" {
  description = "Snowflake username for the Terraform service account"
  type        = string
}

variable "snowflake_password" {
  description = "Password for the Terraform service account (leave empty when using private key)"
  type        = string
  default     = ""
  sensitive   = true
}

variable "snowflake_private_key_path" {
  description = "Path to the PEM private key file for key-pair authentication (preferred over password)"
  type        = string
  default     = ""
}

variable "snowflake_admin_role" {
  description = "Snowflake role used by Terraform to manage infrastructure (typically SYSADMIN or ACCOUNTADMIN)"
  type        = string
  default     = "SYSADMIN"
}

variable "snowflake_warehouse" {
  description = "Default Snowflake warehouse used by the Terraform provider session"
  type        = string
  default     = "INGESTION_WH"
}

variable "environment" {
  description = "Deployment environment (dev | staging | prod)"
  type        = string
  default     = "dev"

  validation {
    condition     = contains(["dev", "staging", "prod"], var.environment)
    error_message = "environment must be one of: dev, staging, prod"
  }
}

variable "data_retention_days" {
  description = "Default Snowflake Time Travel retention window in days"
  type        = number
  default     = 7

  validation {
    condition     = var.data_retention_days >= 0 && var.data_retention_days <= 90
    error_message = "data_retention_days must be between 0 and 90"
  }
}

variable "tags" {
  description = "Additional tags / labels to apply to cloud resources (for cost allocation)"
  type        = map(string)
  default     = {}
}
