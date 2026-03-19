# Fintech Data Pipeline on Azure — Operations Guide

## Table of Contents
1. [Prerequisites Checklist](#prerequisites-checklist)
2. [Repository Structure](#repository-structure)
3. [Step-by-Step Deployment](#step-by-step-deployment)
4. [Configure the Office365 Logic App Connection](#configure-the-office365-logic-app-connection)
5. [How to Update Source Table Name and Primary Key](#how-to-update-source-table-name-and-primary-key)
6. [How to Test the Pipeline Manually](#how-to-test-the-pipeline-manually)
7. [How to Simulate Schema Drift and Verify the Alert](#how-to-simulate-schema-drift-and-verify-the-alert)
8. [Troubleshooting](#troubleshooting)
9. [Day-2 Operations](#day-2-operations)

---

## Prerequisites Checklist

Complete all items before deploying.

### Azure Account
- [ ] Active Azure subscription with **Contributor** or **Owner** role on the target resource group
- [ ] Permission to create role assignments (needed to grant ADF Managed Identity access to Key Vault) — requires **User Access Administrator** or **Owner**
- [ ] Source Azure SQL Database already created and accessible
- [ ] Target Azure SQL Database already created and accessible
- [ ] Source SQL admin username and password available
- [ ] Target SQL admin username and password available
- [ ] An Office365/Exchange email account available to authorize the alert connector

### Local Tools
- [ ] **Azure CLI** >= 2.50.0 — [Install guide](https://docs.microsoft.com/en-us/cli/azure/install-azure-cli)
  ```bash
  az --version
  ```
- [ ] **Bicep CLI** — installed automatically by deploy.sh, or manually:
  ```bash
  az bicep install
  az bicep version
  ```
- [ ] **jq** >= 1.6 — used by deploy.sh to parse outputs
  ```bash
  # macOS
  brew install jq
  # Ubuntu/Debian
  sudo apt-get install jq
  # Windows (Git Bash / WSL)
  winget install jqlang.jq
  ```
- [ ] **Bash** — deploy.sh requires bash (Git Bash on Windows, native on macOS/Linux)

### Firewall / Network
- [ ] Your local machine's IP is whitelisted on both SQL Server firewalls (for testing)
- [ ] Both SQL Servers have **Allow Azure services** enabled (for ADF connectivity)

---

## Repository Structure

```
.
├── main.bicep              # All Azure resources (IaC)
├── parameters.prod.json    # Parameter file with placeholders
├── deploy.sh               # End-to-end deployment script
├── architecture.md         # Architecture + Mermaid diagrams
└── README.md               # This file
```

---

## Step-by-Step Deployment

### Step 1: Clone and prepare

```bash
# If working from a local copy
cd /path/to/this/project
chmod +x deploy.sh
```

### Step 2: Log in to Azure CLI

```bash
az login

# List subscriptions
az account list --output table

# Set the correct subscription
az account set --subscription "<YOUR_SUBSCRIPTION_ID>"
```

### Step 3: Verify your source and target SQL databases

Confirm both databases exist and you can connect:

```bash
# Test source (replace values)
az sql db show \
  --resource-group "<SOURCE_RG>" \
  --server "<SOURCE_SERVER_NAME>" \
  --name "<SOURCE_DB_NAME>"

# Test target
az sql db show \
  --resource-group "<TARGET_RG>" \
  --server "<TARGET_SERVER_NAME>" \
  --name "<TARGET_DB_NAME>"
```

Both commands should return without error.

### Step 4: Run the deployment script

```bash
./deploy.sh
```

The script will interactively prompt you for:
- Resource group name (will be created if it doesn't exist)
- Azure region (e.g., `eastus`, `westeurope`)
- Source SQL Server FQDN (e.g., `my-source-server.database.windows.net`)
- Source SQL Database name
- Source SQL admin username and password
- Source table name (default: `dbo.SourceTable`)
- Target SQL Server FQDN
- Target SQL Database name
- Target SQL admin username and password
- Target table name (default: `dbo.TargetTable`)
- Alert email address

**Optional flags:**

```bash
# Validate template without deploying
./deploy.sh --validate-only

# Preview what would change (what-if analysis)
./deploy.sh --what-if

# Pass RG and location as flags (skip those prompts)
./deploy.sh --rg my-resource-group --location eastus
```

### Step 5: Note the deployment outputs

After successful deployment, the script prints:

```
Key Vault Name:         fintech-kv-xxxxxxxxxx
Data Factory Name:      fintech-adf-xxxxxxxxxx
ADF Managed Identity:   xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
Logic App Name:         fintech-la-alert-xxxxxxxxxx
Office365 Connection:   fintech-office365-conn
```

Save these values — you'll need the Logic App and Office365 Connection names in Step 6.

### Step 6: Authorize the Office365 Connection (required)

See [Configure the Office365 Logic App Connection](#configure-the-office365-logic-app-connection) below.

### Step 7: Verify the ADF trigger is running

```bash
az datafactory trigger show \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --trigger-name "TR_DailyMidnight" \
  --query "properties.runtimeState"
```

Expected output: `"Started"`

If it shows `"Stopped"`, start it:

```bash
az datafactory trigger start \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --trigger-name "TR_DailyMidnight"
```

---

## Configure the Office365 Logic App Connection

The Office365 API connection requires **manual OAuth authorization** after deployment. This is a Microsoft requirement for delegated email sending — it cannot be automated via IaC.

### Via Azure Portal (recommended)

1. Open [Azure Portal](https://portal.azure.com)
2. Navigate to **Resource Groups** → your resource group
3. Find the resource named `fintech-office365-conn` (type: API Connection)
4. In the left menu, click **Edit API connection**
5. Click **Authorize**
6. Sign in with the Office365/Exchange account that will **send** alert emails
   - This does not have to be the same as the alert recipient
   - The account needs an active Office365 mailbox
7. After authorization, click **Save**
8. Verify the connection shows **Status: Connected**

### Via Azure CLI (alternative)

```bash
# Get the OAuth authorization URL
az resource show \
  --resource-group "<RESOURCE_GROUP>" \
  --resource-type "Microsoft.Web/connections" \
  --name "fintech-office365-conn" \
  --query "properties.statuses"
```

If the status is not `Connected`, use the Portal method above.

### Test the email connection

Send a test trigger to the Logic App:

```bash
# Get the Logic App callback URL
CALLBACK_URL=$(az logic workflow trigger list-callback-url \
  --resource-group "<RESOURCE_GROUP>" \
  --workflow-name "<LOGIC_APP_NAME>" \
  --trigger-name "manual" \
  --query value -o tsv)

# Send a test payload
curl -X POST "${CALLBACK_URL}" \
  -H "Content-Type: application/json" \
  -d '{
    "pipelineName": "PL_DailyDataCopy",
    "runId": "test-run-id-12345",
    "timestamp": "'"$(date -u +%Y-%m-%dT%H:%M:%SZ)"'",
    "errorMessage": "TEST: This is a test alert",
    "schemaChangeDetails": "TEST: No real schema change",
    "severity": "Test"
  }'
```

You should receive an email within 1-2 minutes at your configured alert address.

---

## How to Update the Source Table Name and Primary Key

### Change the source or target table

The table names are set as Bicep parameters. To change them, redeploy with updated values:

```bash
az deployment group create \
  --resource-group "<RESOURCE_GROUP>" \
  --template-file main.bicep \
  --parameters sourceTableName="dbo.NewSourceTable" targetTableName="dbo.NewTargetTable" \
  ... (other parameters)
```

Or edit the ADF Dataset directly in the Portal / ADF Studio:

1. Open ADF Studio: https://adf.azure.com
2. Navigate to **Author** → **Datasets** → `DS_SourceSQL`
3. Update the **Schema** and **Table** fields
4. Click **Publish all**

### Configure UPSERT key column (Primary Key)

The Copy Activity sink uses `writeBehavior: upsert`. To specify which column(s) are the upsert key:

1. Open ADF Studio → **Author** → **Pipelines** → `PL_DailyDataCopy`
2. Click the **Copy_SourceToTarget** activity
3. Go to the **Sink** tab
4. Under **Upsert settings**, set **Key columns** to your primary key column(s)
5. Click **Publish all**

Without a key column configured, ADF will use the table's primary key from the target SQL table definition.

---

## How to Test the Pipeline Manually

### Via Azure CLI

```bash
# Trigger a manual run
RUN_ID=$(az datafactory pipeline create-run \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --pipeline-name "PL_DailyDataCopy" \
  --query runId -o tsv)

echo "Run ID: ${RUN_ID}"

# Poll status every 30 seconds
while true; do
  STATUS=$(az datafactory pipeline-run show \
    --resource-group "<RESOURCE_GROUP>" \
    --factory-name "<ADF_NAME>" \
    --run-id "${RUN_ID}" \
    --query status -o tsv)
  echo "$(date -u): Status = ${STATUS}"
  if [[ "${STATUS}" == "Succeeded" ]] || [[ "${STATUS}" == "Failed" ]] || [[ "${STATUS}" == "Cancelled" ]]; then
    break
  fi
  sleep 30
done

echo "Final status: ${STATUS}"
```

### Via ADF Studio

1. Open [ADF Studio](https://adf.azure.com)
2. Navigate to **Author** → **Pipelines** → `PL_DailyDataCopy`
3. Click **Add trigger** → **Trigger now**
4. Click **OK**
5. Navigate to **Monitor** → **Pipeline runs** to watch progress

### Verify data was copied

After the run succeeds, connect to your target SQL database and verify:

```sql
SELECT COUNT(*) FROM dbo.TargetTable;
SELECT TOP 10 * FROM dbo.TargetTable ORDER BY 1 DESC;
```

---

## How to Simulate Schema Drift and Verify the Alert Fires

This test verifies the end-to-end alert flow works before a real incident occurs.

### Step 1: Add a new column to the source table

Connect to your **source** SQL Database and run:

```sql
-- Add a column that does NOT exist in the target table
ALTER TABLE dbo.SourceTable ADD test_drift_column NVARCHAR(50) NULL;
```

### Step 2: Trigger the pipeline manually

```bash
RUN_ID=$(az datafactory pipeline create-run \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --pipeline-name "PL_DailyDataCopy" \
  --query runId -o tsv)

echo "Run ID: ${RUN_ID}"
```

### Step 3: Observe the pipeline fail

The Copy Activity will fail because the new column `test_drift_column` in source has no mapping in the target dataset schema. Expected error:

```
ErrorCode=UserErrorSchemaColumnNameMismatch
Message: Column 'test_drift_column' does not exist in the sink dataset schema.
```

Monitor in ADF Studio: **Monitor** → **Pipeline runs** — the run should show **Failed** status within a few minutes.

### Step 4: Verify the alert fires

- **Azure Monitor Alert**: Go to **Monitor** → **Alerts** in the Azure Portal. The alert `fintech-alert-adf-pipeline-failure` should appear as **Fired** within 5 minutes.
- **Action Group**: The Action Group `fintech-ag-*` should show activity under **Monitor** → **Action groups** → **History**.
- **Email**: You should receive an alert email at your configured address within 5-10 minutes.
- **Logic App**: Go to the Logic App `fintech-la-alert-*` → **Runs history** — you should see a successful run with the email sent.

### Step 5: Clean up the test column

After verifying the alert, remove the test column to restore normal operation:

```sql
ALTER TABLE dbo.SourceTable DROP COLUMN test_drift_column;
```

Then re-run the pipeline to confirm it succeeds again.

---

## Troubleshooting

### Pipeline fails with "Invalid object name" error

**Cause**: The source or target table does not exist with the configured name.

**Fix**:
1. Verify the table exists in the correct database:
   ```sql
   SELECT TABLE_SCHEMA, TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'SourceTable';
   ```
2. Update the table name in ADF Studio → Datasets, or redeploy with the correct `sourceTableName` parameter.

---

### Pipeline fails with "Login failed for user" error

**Cause**: SQL credentials in Key Vault are incorrect, or the SQL Server firewall is blocking ADF.

**Fix**:
1. Check the Key Vault secret value:
   ```bash
   az keyvault secret show \
     --vault-name "<KV_NAME>" \
     --name "source-sql-connection-string" \
     --query value -o tsv
   ```
2. Ensure **Allow Azure services and resources to access this server** is enabled on both SQL Servers:
   ```bash
   az sql server firewall-rule create \
     --resource-group "<SQL_RG>" \
     --server "<SQL_SERVER_NAME>" \
     --name "AllowAzureServices" \
     --start-ip-address 0.0.0.0 \
     --end-ip-address 0.0.0.0
   ```

---

### ADF cannot access Key Vault secrets

**Cause**: ADF Managed Identity does not have the Key Vault Secrets User role.

**Fix**:
```bash
# Get ADF principal ID
ADF_PRINCIPAL=$(az datafactory show \
  --resource-group "<RESOURCE_GROUP>" \
  --name "<ADF_NAME>" \
  --query identity.principalId -o tsv)

# Get Key Vault resource ID
KV_ID=$(az keyvault show \
  --resource-group "<RESOURCE_GROUP>" \
  --name "<KV_NAME>" \
  --query id -o tsv)

# Assign Key Vault Secrets User role
az role assignment create \
  --assignee "${ADF_PRINCIPAL}" \
  --role "Key Vault Secrets User" \
  --scope "${KV_ID}"
```

---

### No alert email received after pipeline failure

Work through this checklist:

1. **Check the alert rule fired**:
   Azure Portal → Monitor → Alerts → check "Fired" tab

2. **Check the Action Group triggered**:
   Azure Portal → Monitor → Action groups → `fintech-ag-*` → History

3. **Check Log Analytics received the pipeline failure log**:
   Azure Portal → Log Analytics workspace → Logs:
   ```kusto
   AzureDiagnostics
   | where ResourceType == "FACTORIES/PIPELINES"
   | where status_s == "Failed"
   | order by TimeGenerated desc
   | take 10
   ```
   If no logs appear, ADF diagnostic settings may not be configured. Re-run the Bicep deployment.

4. **Check the Logic App ran**:
   Azure Portal → Logic App → Runs history. If it ran but email was not sent, check the Office365 connection is authorized (see [Configure the Office365 Logic App Connection](#configure-the-office365-logic-app-connection)).

5. **Check the alert email inbox and spam folder**:
   The email comes from the authorized Office365 account, not Azure.

---

### ADF trigger is not starting pipelines

**Cause**: Trigger may be in Stopped state.

**Fix**:
```bash
az datafactory trigger start \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --trigger-name "TR_DailyMidnight"
```

---

### Bicep deployment fails with "RoleAssignmentExists" error

**Cause**: A role assignment with the same GUID already exists (idempotency issue on re-deploy).

**Fix**: This is safe to ignore — the existing role assignment is identical to what was requested. The deployment will still succeed for all other resources.

---

### Key Vault purge protection prevents re-deployment to same name

**Cause**: Key Vault with purge protection cannot be recreated with the same name within 90 days of deletion.

**Fix**: Use a different prefix parameter to generate a new unique Key Vault name, or recover the deleted Key Vault:
```bash
az keyvault recover --name "<KV_NAME>"
```

---

## Day-2 Operations

### Update a secret (e.g., rotated SQL password)

```bash
az keyvault secret set \
  --vault-name "<KV_NAME>" \
  --name "source-sql-connection-string" \
  --value "Server=tcp:...;Password=<NEW_PASSWORD>;..."
```

ADF picks up the new secret value on the next pipeline run — no restart required.

### View pipeline run history

```bash
az datafactory pipeline-run query-by-factory \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --last-updated-after "$(date -u -d '7 days ago' +%Y-%m-%dT%H:%M:%SZ)" \
  --last-updated-before "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --output table
```

### View Key Vault audit logs

```kusto
-- Run in Log Analytics
AzureDiagnostics
| where ResourceType == "VAULTS"
| where OperationName == "SecretGet"
| project TimeGenerated, CallerIPAddress, identity_claim_appid_g, requestUri_s
| order by TimeGenerated desc
```

### Disable the daily trigger temporarily (e.g., maintenance window)

```bash
az datafactory trigger stop \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --trigger-name "TR_DailyMidnight"

# Re-enable after maintenance
az datafactory trigger start \
  --resource-group "<RESOURCE_GROUP>" \
  --factory-name "<ADF_NAME>" \
  --trigger-name "TR_DailyMidnight"
```

### Add a second alert email recipient

In Azure Portal → Monitor → Action groups → `fintech-ag-*` → Edit → Add another Email/SMS/Push/Voice receiver.

Or redeploy with an updated action group via Bicep if you add the additional email as a parameter.
