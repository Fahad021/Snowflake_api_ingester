# Network Policy & Access Control

This document describes how Snowflake network policies, VPN/private-link setup, and key rotation procedures should be configured for the Snowflake API Ingester environment.

---

## 1. Snowflake Network Policy

A Snowflake [Network Policy](https://docs.snowflake.com/en/user-guide/network-policies.html) restricts which IP addresses may authenticate to your Snowflake account. The ingester's service account (`SVC_INGESTER`) should be bound to a policy that allows **only** the IPs of the hosts running the pipeline (CI runners, Airflow workers, or NAT-gateway egress IPs).

### 1.1 Policy Structure

```sql
-- Create the allowlist policy
CREATE NETWORK POLICY ingester_network_policy
  ALLOWED_IP_LIST = (
    '203.0.113.10/32',     -- Production NAT gateway
    '203.0.113.11/32',     -- DR / secondary NAT gateway
    '10.0.0.0/8'           -- Internal VPC CIDR (if using PrivateLink)
  )
  BLOCKED_IP_LIST = ();

-- Attach the policy to the service account
ALTER USER SVC_INGESTER SET NETWORK_POLICY = ingester_network_policy;

-- Verify
SHOW PARAMETERS LIKE 'NETWORK_POLICY' FOR USER SVC_INGESTER;
```

### 1.2 Account-Level Policy (additional hardening)

For maximum security, apply a network policy at the **account** level as well. This covers all users including admins:

```sql
ALTER ACCOUNT SET NETWORK_POLICY = ingester_network_policy;
```

> **Note:** Account-level policies block access to the Snowflake UI from non-allowlisted IPs. Ensure all admin workstations or jump-boxes are included before applying.

---

## 2. Recommended VPN / AWS PrivateLink Setup

### 2.1 AWS PrivateLink (preferred)

Snowflake supports [AWS PrivateLink](https://docs.snowflake.com/en/user-guide/admin-security-privatelink.html), which routes traffic from your VPC to Snowflake without traversing the public internet.

**Steps:**

1. Enable PrivateLink on the Snowflake account (Snowflake Business Critical tier required):
   ```sql
   -- Retrieve the PrivateLink endpoint for your account
   SELECT SYSTEM$GET_PRIVATELINK_CONFIG();
   ```
2. In AWS, create a VPC Endpoint using the service name returned above.
3. Update DNS: create a Private Hosted Zone in Route 53 pointing `<account>.snowflakecomputing.com` to the VPC endpoint DNS.
4. Update the `SNOWFLAKE_ACCOUNT` environment variable to use the PrivateLink URL:
   ```
   SNOWFLAKE_ACCOUNT=myorg-myaccount.privatelink
   ```
5. Add the VPC's NAT gateway IP to the Snowflake network policy allowlist.

### 2.2 Site-to-Site VPN (alternative)

If PrivateLink is not available, use a site-to-site VPN between your data center/cloud VPC and the IP ranges Snowflake advertises for your region. Obtain the current IP ranges from:
```
https://docs.snowflake.com/en/user-guide/admin-security-network-policy.html
```

---

## 3. Terraform — Network Policy Resource

The `infra/terraform/` directory manages Snowflake resources. Add the following to provision the network policy declaratively:

```hcl
# infra/terraform/network_policy.tf

terraform {
  required_providers {
    snowflake = {
      source  = "Snowflake-Labs/snowflake"
      version = "~> 0.89"
    }
  }
}

resource "snowflake_network_policy" "ingester" {
  name    = "INGESTER_NETWORK_POLICY"
  comment = "Restricts SVC_INGESTER to allowlisted egress IPs"

  allowed_ip_list = var.allowed_egress_ips
  blocked_ip_list = []
}

resource "snowflake_network_policy_attachment" "ingester_user" {
  network_policy_name = snowflake_network_policy.ingester.name
  set_for_account     = false
  users               = [var.service_account_username]
}

variable "allowed_egress_ips" {
  description = "CIDR blocks allowed to connect to Snowflake"
  type        = list(string)
}

variable "service_account_username" {
  description = "Snowflake service account to bind the policy to"
  type        = string
  default     = "SVC_INGESTER"
}
```

Apply with:
```bash
terraform plan -var-file=example.tfvars
terraform apply -var-file=example.tfvars
```

---

## 4. Key Rotation Procedures

### 4.1 RSA Key-Pair Rotation (Recommended auth method)

The ingester supports RSA key-pair authentication, which avoids storing passwords and enables zero-downtime rotation.

**Generate a new key pair:**
```bash
# Generate private key (encrypted)
openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM \
  -out rsa_key_new.p8 -passout pass:"${KEY_PASSPHRASE}"

# Extract the public key
openssl rsa -in rsa_key_new.p8 -pubout -out rsa_key_new.pub \
  -passin pass:"${KEY_PASSPHRASE}"
```

**Register the new public key as the secondary key (zero downtime):**
```sql
-- Add new key without removing the old one
ALTER USER SVC_INGESTER SET RSA_PUBLIC_KEY_2 = '<new_public_key_content>';
```

**Rotate the application to use the new key:**
1. Update `SNOWFLAKE_PRIVATE_KEY_PATH` to point to `rsa_key_new.p8`.
2. Deploy the updated configuration (rolling restart for Airflow workers).
3. Verify the pipeline connects successfully.

**Remove the old key:**
```sql
ALTER USER SVC_INGESTER UNSET RSA_PUBLIC_KEY;
-- Promote KEY_2 → KEY_1 for next rotation cycle
ALTER USER SVC_INGESTER SET RSA_PUBLIC_KEY = '<new_public_key_content>';
ALTER USER SVC_INGESTER UNSET RSA_PUBLIC_KEY_2;
```

### 4.2 API Key / Secret Rotation

For OAuth2, API key, or JWT secrets stored as environment variables or in a secrets manager:

1. **Provision the new secret** in AWS Secrets Manager / HashiCorp Vault.
2. **Update the contract YAML** `secret_manager_key` reference if the path changes.
3. **Trigger a rolling restart** of Airflow workers (or the Docker container) so the new secret is loaded.
4. **Revoke the old secret** in the upstream API provider only after confirming the pipeline is healthy.

### 4.3 Rotation Schedule

| Credential Type | Recommended Rotation Period |
|----------------|-----------------------------|
| RSA private key | Every 90 days |
| OAuth2 client secret | Every 90 days |
| API key | Every 180 days or on team member departure |
| Snowflake user password | Disabled — use RSA key-pair only |

> **Automation:** Use a GitHub Actions scheduled workflow or AWS Lambda triggered by Secrets Manager rotation events to automate the rotation steps above.
