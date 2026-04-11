# example.tfvars — fill in real values and NEVER commit secrets to version control.
# Copy this file to terraform.tfvars (which is git-ignored) and populate.

snowflake_account  = "xy12345.us-east-1"   # your Snowflake account identifier
snowflake_username = "svc_terraform"        # service-account username

# Choose ONE of the two authentication methods below:
# Option A — password (simple, less secure)
# snowflake_password = "change_me"

# Option B — key-pair (recommended for production)
snowflake_private_key_path = "~/.snowflake/svc_terraform_rsa.p8"

snowflake_admin_role = "SYSADMIN"
snowflake_warehouse  = "INGESTION_WH"
environment          = "dev"
data_retention_days  = 7

tags = {
  team        = "data-platform"
  cost_center = "engineering"
}
