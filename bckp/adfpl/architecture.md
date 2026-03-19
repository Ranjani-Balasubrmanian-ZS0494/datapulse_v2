# Architecture: Fintech Daily Data Pipeline on Azure

## Table of Contents
1. [Overview](#overview)
2. [Azure Resources Created](#azure-resources-created)
3. [Full Pipeline Flow Diagram](#full-pipeline-flow-diagram)
4. [Alerting Flow Diagram](#alerting-flow-diagram)
5. [Security Design Decisions](#security-design-decisions)
6. [Schema Drift Handling](#schema-drift-handling)
7. [Data Flow Detail](#data-flow-detail)
8. [Compliance & Audit Posture](#compliance--audit-posture)

---

## Overview

This architecture implements a production-grade fintech data pipeline that:
- Runs daily at **midnight UTC** via Azure Data Factory
- Copies data from a **source Azure SQL Database** to a **target Azure SQL Database**
- Detects **schema drift** (new or renamed columns) and fails gracefully
- Sends **email alerts** via Logic App + Office365 within 5 minutes of any failure
- Stores all credentials exclusively in **Azure Key Vault** (never hardcoded)
- Uses **System-Assigned Managed Identity** for ADF → Key Vault access
- Logs all activity to **Log Analytics** with 90-day retention for fintech audit compliance

---

## Azure Resources Created

| Resource | Type | Purpose |
|---|---|---|
| `fintech-law-*` | Log Analytics Workspace | Centralized diagnostics, 90-day retention |
| `fintech-kv-*` | Azure Key Vault | Secrets storage (connection strings, passwords) |
| `fintech-adf-*` | Azure Data Factory | Pipeline orchestration + daily trigger |
| `fintech-la-alert-*` | Azure Logic App | HTTP-triggered email alert sender |
| `fintech-office365-conn` | API Connection (Office365) | OAuth connector for Logic App email |
| `fintech-ag-*` | Azure Monitor Action Group | Routes alerts to email + Logic App |
| `fintech-alert-adf-pipeline-failure` | Scheduled Query Alert Rule | Fires within 5 min of pipeline failure |

### Pre-existing Resources (Referenced, Not Created)

| Resource | Type | Role |
|---|---|---|
| Source Azure SQL Server | Azure SQL | Data source |
| Source Azure SQL Database | Azure SQL | Contains the table to copy from |
| Target Azure SQL Server | Azure SQL | Data destination |
| Target Azure SQL Database | Azure SQL | Receives copied data |

---

## Full Pipeline Flow Diagram

```mermaid
flowchart TD
    subgraph Secrets["Azure Key Vault (RBAC)"]
        KV_SRC["Secret: source-sql-connection-string"]
        KV_TGT["Secret: target-sql-connection-string"]
    end

    subgraph ADF["Azure Data Factory"]
        TRIGGER["Trigger: TR_DailyMidnight\n(Daily 00:00 UTC)"]
        PIPELINE["Pipeline: PL_DailyDataCopy"]
        ACTIVITY["Copy Activity: Copy_SourceToTarget\nschema drift detection ON\nretry = 0"]
        LS_KV["Linked Service: LS_AzureKeyVault\n(Managed Identity)"]
        LS_SRC["Linked Service: LS_SourceSQL\n(KV secret ref)"]
        LS_TGT["Linked Service: LS_TargetSQL\n(KV secret ref)"]
        DS_SRC["Dataset: DS_SourceSQL"]
        DS_TGT["Dataset: DS_TargetSQL"]
    end

    subgraph SourceDB["Source Azure SQL Database (pre-existing)"]
        SRC_TABLE["dbo.SourceTable"]
    end

    subgraph TargetDB["Target Azure SQL Database (pre-existing)"]
        TGT_TABLE["dbo.TargetTable"]
    end

    subgraph MI["System-Assigned Managed Identity"]
        ADF_MI["ADF Identity\n(Key Vault Secrets User role)"]
    end

    TRIGGER -->|"schedules"| PIPELINE
    PIPELINE --> ACTIVITY
    ACTIVITY --> DS_SRC
    ACTIVITY --> DS_TGT
    DS_SRC --> LS_SRC
    DS_TGT --> LS_TGT
    LS_SRC -->|"secret ref"| LS_KV
    LS_TGT -->|"secret ref"| LS_KV
    LS_KV -->|"MI auth"| ADF_MI
    ADF_MI -->|"RBAC: Secrets User"| KV_SRC
    ADF_MI -->|"RBAC: Secrets User"| KV_TGT
    KV_SRC -->|"conn string"| LS_SRC
    KV_TGT -->|"conn string"| LS_TGT
    LS_SRC -->|"TLS 1.2"| SRC_TABLE
    LS_TGT -->|"TLS 1.2"| TGT_TABLE
    SRC_TABLE -->|"SELECT *"| ACTIVITY
    ACTIVITY -->|"UPSERT"| TGT_TABLE

    style Secrets fill:#fff3cd,stroke:#ffc107
    style ADF fill:#cce5ff,stroke:#004085
    style SourceDB fill:#d4edda,stroke:#28a745
    style TargetDB fill:#d4edda,stroke:#28a745
    style MI fill:#e2d9f3,stroke:#6f42c1
```

---

## Alerting Flow Diagram

```mermaid
flowchart TD
    subgraph ADF_FAIL["ADF Pipeline Failure"]
        FAIL["PL_DailyDataCopy\nstatus = Failed"]
    end

    subgraph LAW["Log Analytics Workspace"]
        DIAG["AzureDiagnostics table\nActivityRuns / PipelineRuns"]
        QUERY["Alert Query\nfilter: status_s == 'Failed'\npipelineName_s == 'PL_DailyDataCopy'"]
    end

    subgraph ALERT["Azure Monitor Alert Rule"]
        RULE["Scheduled Query Rule\nEval Frequency: PT5M\nWindow: PT5M\nSeverity: 1 (Error)"]
    end

    subgraph AG["Action Group: FintechADF"]
        EMAIL_RCV["Email Receiver\nalerts@company.com"]
        LA_RCV["Logic App Receiver\n(HTTP POST)"]
    end

    subgraph LOGIC["Logic App: fintech-la-alert-*"]
        HTTP_TRIGGER["HTTP Request Trigger\n(Common Alert Schema)"]
        SEND_EMAIL["Office365: Send Email\nTo, Subject, HTML Body"]
    end

    subgraph O365["Office365 / Exchange"]
        INBOX["Alert Email Received\n- Pipeline Name\n- Run ID\n- Timestamp\n- Error Message\n- Schema Change Details"]
    end

    FAIL -->|"Diagnostic logs"| DIAG
    DIAG --> QUERY
    QUERY -->|"count > 0"| RULE
    RULE -->|"fires within 5 min"| AG
    AG --> EMAIL_RCV
    AG --> LA_RCV
    EMAIL_RCV -->|"direct email"| INBOX
    LA_RCV --> HTTP_TRIGGER
    HTTP_TRIGGER --> SEND_EMAIL
    SEND_EMAIL -->|"HTML email"| INBOX

    style ADF_FAIL fill:#f8d7da,stroke:#dc3545
    style LAW fill:#cce5ff,stroke:#004085
    style ALERT fill:#fff3cd,stroke:#ffc107
    style AG fill:#d4edda,stroke:#28a745
    style LOGIC fill:#e2d9f3,stroke:#6f42c1
    style O365 fill:#d1ecf1,stroke:#0c5460
```

---

## Security Design Decisions

### 1. No Hardcoded Credentials
All database passwords and connection strings are stored in Azure Key Vault as secrets. ADF linked services reference Key Vault secrets using `AzureKeyVaultSecret` type references — the plaintext credential never appears in ADF configuration, ARM templates, or logs.

### 2. System-Assigned Managed Identity
ADF uses a System-Assigned Managed Identity to authenticate to Key Vault. This eliminates service principal credential rotation. The identity is granted only the `Key Vault Secrets User` role (read secrets, no write/delete), following least-privilege.

### 3. RBAC Over Access Policies
Key Vault is configured with `enableRbacAuthorization: true`. This means all access is controlled via Azure RBAC role assignments rather than legacy Key Vault access policies — aligning with Azure security best practices and enabling audit via Azure Activity Log.

### 4. TLS 1.2 Enforced
All SQL connection strings include `Encrypt=True;TrustServerCertificate=False;` which enforces TLS encryption over the wire. Azure SQL enforces TLS 1.2 as the minimum by default.

### 5. Soft Delete + Purge Protection on Key Vault
Key Vault has 90-day soft-delete and purge protection enabled. This prevents accidental or malicious deletion of secrets, which is critical in fintech environments where connection strings may be in active use.

### 6. Diagnostic Logging on All Resources
Every resource (Key Vault, ADF, Logic App) sends diagnostic logs and metrics to Log Analytics. Log Analytics retains data for 90 days, meeting typical fintech audit requirements. The `AuditEvent` category on Key Vault logs every secret access — providing a full trail of who accessed credentials and when.

### 7. Logic App System-Assigned Identity
The alert Logic App also uses a System-Assigned Managed Identity, future-proofing it for accessing Key Vault or other Azure resources without additional credentials.

### 8. Alert Email Uses Common Alert Schema
The Action Group emits the Common Alert Schema, ensuring consistent, parseable payloads for both the email receiver and the Logic App receiver, and making it easy to integrate additional consumers (PagerDuty, ServiceNow, etc.) later.

---

## Schema Drift Handling

### What is schema drift?
Schema drift occurs when the source table's structure changes without the pipeline being updated:
- New columns added to the source table
- Columns renamed in the source table
- Column data type changes

### How this pipeline detects and handles it

#### Detection Mechanism
The Copy Activity is configured with:
- `validateDataConsistency: true` — ADF validates row counts and data integrity after copy
- `typeConversionSettings.allowDataTruncation: false` — Any column type mismatch causes failure
- The `TabularTranslator` with strict mapping means any unmapped column from source causes the activity to throw an error

When ADF cannot map a new or renamed source column to the target schema, the Copy Activity **fails immediately** with error code `UserErrorSchemaColumnNameMismatch` or similar.

#### Failure Propagation
```
Copy Activity FAILS
    → Pipeline status = Failed
        → AzureDiagnostics log entry written (status_s = "Failed")
            → Scheduled Query Alert Rule fires (within 5 min)
                → Action Group triggers
                    → Email sent directly to alert address
                    → Logic App HTTP trigger called
                        → HTML email sent via Office365
```

#### What the alert contains
The alert email includes:
- **Pipeline Name**: `PL_DailyDataCopy`
- **Run ID**: The unique GUID for the failed pipeline run
- **Timestamp**: UTC time of failure
- **Error Message**: The ADF error message (e.g., `Column 'new_column' in source is not found in sink mapping`)
- **Schema Change Details**: Extracted from the error payload by the Logic App

#### Retry Policy
The Copy Activity has `retry: 0` — it does **not** retry on failure. This is intentional: a schema drift failure is a configuration issue that requires human intervention, not a transient network error. Retrying would waste compute and delay the alert.

#### Resolution Workflow
1. Receive alert email with schema change details
2. Inspect the source table in the source SQL Database
3. Update the ADF pipeline's column mapping OR update the target table schema
4. Re-run the pipeline manually to validate
5. Confirm next scheduled run succeeds

---

## Data Flow Detail

```
Source SQL DB
  └─ SELECT * FROM dbo.SourceTable WITH (NOLOCK)   ← read with NOLOCK for minimal locking
       ↓
ADF Copy Activity (in Azure IR)
  ├─ Column mapping validated against dataset schema
  ├─ Type conversion with no truncation allowed
  └─ Data consistency validation post-copy
       ↓
Target SQL DB
  └─ UPSERT into dbo.TargetTable (autoCreate if not exists)
```

### Connection Security
- All connections use `Encrypt=True` (TLS 1.2+)
- Connection strings fetched at runtime from Key Vault via Managed Identity
- No credentials cached in ADF runtime memory beyond the pipeline run

---

## Compliance & Audit Posture

| Requirement | Implementation |
|---|---|
| 90-day log retention | Log Analytics workspace `retentionInDays: 90` |
| Credential audit trail | Key Vault `AuditEvent` logs to Log Analytics |
| Pipeline execution audit | ADF `PipelineRuns`, `ActivityRuns`, `TriggerRuns` logs |
| Alert audit | Logic App `WorkflowRuntime` logs + Action Group history |
| No plaintext secrets | All secrets in Key Vault, never in code or config |
| RBAC access control | Key Vault RBAC, ADF Managed Identity, least-privilege |
| Encryption in transit | TLS 1.2 enforced on all SQL connections |
| Soft delete / recovery | Key Vault 90-day soft delete + purge protection |
