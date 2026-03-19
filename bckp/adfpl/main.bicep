// ============================================================
// main.bicep - Student Marks Transformation Pipeline
// ============================================================
// Business Logic:
//   Source : dbo.StudentMarks
//            (StudentId, StudentName, Language1, Language2,
//             Maths, Science, SocialScience)
//
//   Transform: Physics   = Science / 3
//              Chemistry = Science / 3
//              Biology   = Science / 3
//
//   Target : dbo.StudentMarksTransformed
//            (StudentId, StudentName, Language1, Language2,
//             Maths, Physics, Chemistry, Biology, SocialScience)
//
//   Schema Drift: If source columns change (e.g. Science renamed
//   to civic/geography/history), the SQL query fails immediately,
//   pipeline breaks, and alert email is sent.
//
// Schedule : Every 1 hour
// Alert To : ranjani.bala@zucisystems.com
// ============================================================

targetScope = 'resourceGroup'

// ---- Parameters ----

@description('Azure region for all resources')
param location string

@description('Resource name prefix (3-10 lowercase chars)')
@minLength(3)
@maxLength(10)
param prefix string = 'marks'

@description('Source SQL Server admin username')
@minLength(4)
param sourceSqlAdminUsername string

@description('Source SQL Server admin password (min 12 chars)')
@secure()
@minLength(12)
param sourceSqlAdminPassword string

@description('Target SQL Server admin username')
@minLength(4)
param targetSqlAdminUsername string

@description('Target SQL Server admin password (min 12 chars)')
@secure()
@minLength(12)
param targetSqlAdminPassword string

@description('Alert email address for pipeline failures')
param alertEmailAddress string = 'ranjani.bala@zucisystems.com'

@description('Tags applied to all resources')
param tags object = {
  project: 'student-marks-pipeline'
  managedBy: 'bicep'
}

// ---- Variables ----

var suffix           = uniqueString(resourceGroup().id)
var srcSqlSvrName    = '${prefix}-src-${suffix}'
var tgtSqlSvrName    = '${prefix}-tgt-${suffix}'
var kvName           = '${prefix}-kv-${suffix}'
var lawName          = '${prefix}-law-${suffix}'
var adfName          = '${prefix}-adf-${suffix}'
var logicAppName     = '${prefix}-la-${suffix}'
var actionGroupName  = '${prefix}-ag-${suffix}'
var o365ConnName     = '${prefix}-o365-conn'

var srcDbName  = 'SourceDB'
var tgtDbName  = 'TargetDB'

// Connection strings — built from created resource FQDNs
var srcConnStr = 'Server=tcp:${srcSqlServer.properties.fullyQualifiedDomainName},1433;Initial Catalog=${srcDbName};Persist Security Info=False;User ID=${sourceSqlAdminUsername};Password=${sourceSqlAdminPassword};MultipleActiveResultSets=False;Encrypt=True;TrustServerCertificate=False;Connection Timeout=30;'
var tgtConnStr = 'Server=tcp:${tgtSqlServer.properties.fullyQualifiedDomainName},1433;Initial Catalog=${tgtDbName};Persist Security Info=False;User ID=${targetSqlAdminUsername};Password=${targetSqlAdminPassword};MultipleActiveResultSets=False;Encrypt=True;TrustServerCertificate=False;Connection Timeout=30;'

// Transformation SQL query:
//   Splits Science into Physics / Chemistry / Biology (each = Science/3).
//   References exact column names → if source renames Science or SocialScience,
//   this query throws "Invalid column name" → ADF fails → alert fires.
var transformQuery = '''
SELECT
  StudentId,
  StudentName,
  Language1,
  Language2,
  Maths,
  CAST(Science AS DECIMAL(10,2)) / 3.0 AS Physics,
  CAST(Science AS DECIMAL(10,2)) / 3.0 AS Chemistry,
  CAST(Science AS DECIMAL(10,2)) / 3.0 AS Biology,
  SocialScience
FROM dbo.StudentMarks
'''

// Auto-creates target table on first run if it does not exist
var tgtPreCopyScript = '''
IF NOT EXISTS (
  SELECT 1 FROM sys.tables t
  JOIN sys.schemas s ON t.schema_id = s.schema_id
  WHERE s.name = 'dbo' AND t.name = 'StudentMarksTransformed'
)
CREATE TABLE dbo.StudentMarksTransformed (
  StudentId     INT            NOT NULL,
  StudentName   NVARCHAR(200)  NULL,
  Language1     DECIMAL(6,2)   NULL,
  Language2     DECIMAL(6,2)   NULL,
  Maths         DECIMAL(6,2)   NULL,
  Physics       DECIMAL(6,2)   NULL,
  Chemistry     DECIMAL(6,2)   NULL,
  Biology       DECIMAL(6,2)   NULL,
  SocialScience DECIMAL(6,2)   NULL,
  LoadedAt      DATETIME2      DEFAULT SYSUTCDATETIME(),
  CONSTRAINT PK_SMT PRIMARY KEY (StudentId)
)
'''

// ============================================================
// LOG ANALYTICS WORKSPACE (90-day retention)
// ============================================================

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2022-10-01' = {
  name: lawName
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 90
    features: { enableLogAccessUsingOnlyResourcePermissions: true }
    workspaceCapping: { dailyQuotaGb: -1 }
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

// ============================================================
// SOURCE SQL SERVER + DATABASE
// ============================================================

resource srcSqlServer 'Microsoft.Sql/servers@2023-05-01-preview' = {
  name: srcSqlSvrName
  location: location
  tags: tags
  properties: {
    administratorLogin: sourceSqlAdminUsername
    administratorLoginPassword: sourceSqlAdminPassword
    minimalTlsVersion: '1.2'
    publicNetworkAccess: 'Enabled'
  }
}

// Allow Azure services (ADF) to connect
resource srcFirewall 'Microsoft.Sql/servers/firewallRules@2023-05-01-preview' = {
  parent: srcSqlServer
  name: 'AllowAzureServices'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

resource srcDatabase 'Microsoft.Sql/servers/databases@2023-05-01-preview' = {
  parent: srcSqlServer
  name: srcDbName
  location: location
  tags: tags
  sku: {
    name: 'GP_S_Gen5'
    tier: 'GeneralPurpose'
    family: 'Gen5'
    capacity: 1
  }
  properties: {
    collation: 'SQL_Latin1_General_CP1_CI_AS'
    maxSizeBytes: 5368709120
    zoneRedundant: false
    readScale: 'Disabled'
    autoPauseDelay: 60
    minCapacity: json('0.5')
  }
}

resource srcDbDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'src-db-diag'
  scope: srcDatabase
  properties: {
    workspaceId: logAnalytics.id
    logs: [
      {
        category: 'SQLInsights'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
      {
        category: 'Errors'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
    metrics: [
      {
        category: 'Basic'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
  }
}

// ============================================================
// TARGET SQL SERVER + DATABASE
// ============================================================

resource tgtSqlServer 'Microsoft.Sql/servers@2023-05-01-preview' = {
  name: tgtSqlSvrName
  location: location
  tags: tags
  properties: {
    administratorLogin: targetSqlAdminUsername
    administratorLoginPassword: targetSqlAdminPassword
    minimalTlsVersion: '1.2'
    publicNetworkAccess: 'Enabled'
  }
}

resource tgtFirewall 'Microsoft.Sql/servers/firewallRules@2023-05-01-preview' = {
  parent: tgtSqlServer
  name: 'AllowAzureServices'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

resource tgtDatabase 'Microsoft.Sql/servers/databases@2023-05-01-preview' = {
  parent: tgtSqlServer
  name: tgtDbName
  location: location
  tags: tags
  sku: {
    name: 'GP_S_Gen5'
    tier: 'GeneralPurpose'
    family: 'Gen5'
    capacity: 1
  }
  properties: {
    collation: 'SQL_Latin1_General_CP1_CI_AS'
    maxSizeBytes: 5368709120
    zoneRedundant: false
    readScale: 'Disabled'
    autoPauseDelay: 60
    minCapacity: json('0.5')
  }
}

resource tgtDbDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'tgt-db-diag'
  scope: tgtDatabase
  properties: {
    workspaceId: logAnalytics.id
    logs: [
      {
        category: 'SQLInsights'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
      {
        category: 'Errors'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
    metrics: [
      {
        category: 'Basic'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
  }
}

// ============================================================
// KEY VAULT
// ============================================================

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: kvName
  location: location
  tags: tags
  properties: {
    sku: { family: 'A', name: 'standard' }
    tenantId: subscription().tenantId
    enableRbacAuthorization: false      // Use access policies (no role assignment permission needed)
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: true
    enabledForDeployment: false
    enabledForDiskEncryption: false
    enabledForTemplateDeployment: false
    accessPolicies: []                  // Populated via separate accessPolicies resource below
    networkAcls: {
      defaultAction: 'Allow'
      bypass: 'AzureServices'
    }
  }
}

resource kvDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'kv-diag'
  scope: keyVault
  properties: {
    workspaceId: logAnalytics.id
    logs: [
      {
        category: 'AuditEvent'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
  }
}

resource secretSrcConn 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'source-sql-connection-string'
  properties: {
    value: srcConnStr
    attributes: { enabled: true }
    contentType: 'Source SQL Connection String'
  }
}

resource secretTgtConn 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'target-sql-connection-string'
  properties: {
    value: tgtConnStr
    attributes: { enabled: true }
    contentType: 'Target SQL Connection String'
  }
}

// ============================================================
// AZURE DATA FACTORY
// ============================================================

resource dataFactory 'Microsoft.DataFactory/factories@2018-06-01' = {
  name: adfName
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {
    globalParameters: {}
    publicNetworkAccess: 'Enabled'
  }
}

resource adfDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'adf-diag'
  scope: dataFactory
  properties: {
    workspaceId: logAnalytics.id
    logs: [
      {
        category: 'ActivityRuns'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
      {
        category: 'PipelineRuns'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
      {
        category: 'TriggerRuns'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
  }
}

// Grant ADF Managed Identity access to Key Vault secrets via Access Policy
resource adfKvAccessPolicy 'Microsoft.KeyVault/vaults/accessPolicies@2023-07-01' = {
  parent: keyVault
  name: 'add'
  properties: {
    accessPolicies: [
      {
        tenantId: subscription().tenantId
        objectId: dataFactory.identity.principalId
        permissions: {
          secrets: ['get', 'list']
        }
      }
    ]
  }
}

// ---- Linked Services ----

resource lsKv 'Microsoft.DataFactory/factories/linkedservices@2018-06-01' = {
  parent: dataFactory
  name: 'LS_KeyVault'
  dependsOn: [adfKvAccessPolicy]
  properties: {
    type: 'AzureKeyVault'
    typeProperties: {
      baseUrl: keyVault.properties.vaultUri
    }
  }
}

resource lsSrc 'Microsoft.DataFactory/factories/linkedservices@2018-06-01' = {
  parent: dataFactory
  name: 'LS_SourceSQL'
  dependsOn: [lsKv, secretSrcConn]
  properties: {
    type: 'AzureSqlDatabase'
    typeProperties: {
      connectionString: {
        type: 'AzureKeyVaultSecret'
        store: {
          referenceName: 'LS_KeyVault'
          type: 'LinkedServiceReference'
        }
        secretName: 'source-sql-connection-string'
      }
    }
  }
}

resource lsTgt 'Microsoft.DataFactory/factories/linkedservices@2018-06-01' = {
  parent: dataFactory
  name: 'LS_TargetSQL'
  dependsOn: [lsKv, secretTgtConn]
  properties: {
    type: 'AzureSqlDatabase'
    typeProperties: {
      connectionString: {
        type: 'AzureKeyVaultSecret'
        store: {
          referenceName: 'LS_KeyVault'
          type: 'LinkedServiceReference'
        }
        secretName: 'target-sql-connection-string'
      }
    }
  }
}

// ---- Datasets ----

resource dsSrc 'Microsoft.DataFactory/factories/datasets@2018-06-01' = {
  parent: dataFactory
  name: 'DS_StudentMarks'
  dependsOn: [lsSrc]
  properties: {
    type: 'AzureSqlTable'
    linkedServiceName: {
      referenceName: 'LS_SourceSQL'
      type: 'LinkedServiceReference'
    }
    typeProperties: {
      schema: 'dbo'
      table: 'StudentMarks'
    }
    schema: []
  }
}

resource dsTgt 'Microsoft.DataFactory/factories/datasets@2018-06-01' = {
  parent: dataFactory
  name: 'DS_StudentMarksTransformed'
  dependsOn: [lsTgt]
  properties: {
    type: 'AzureSqlTable'
    linkedServiceName: {
      referenceName: 'LS_TargetSQL'
      type: 'LinkedServiceReference'
    }
    typeProperties: {
      schema: 'dbo'
      table: 'StudentMarksTransformed'
    }
    schema: []
  }
}

// ---- Pipeline ----
// The transformation SQL query explicitly names Science and SocialScience.
// If source schema drifts (e.g. Science → civic, SocialScience → geography),
// SQL Server throws "Invalid column name" → ADF Copy Activity fails →
// Pipeline status = Failed → Monitor alert fires → email sent.

resource pipeline 'Microsoft.DataFactory/factories/pipelines@2018-06-01' = {
  parent: dataFactory
  name: 'PL_HourlyMarksTransfer'
  dependsOn: [dsSrc, dsTgt]
  properties: {
    description: 'Hourly: copy StudentMarks from source, split Science into Physics/Chemistry/Biology, load to target. Fails on schema drift.'
    activities: [
      {
        name: 'Transform_StudentMarks'
        type: 'Copy'
        policy: {
          timeout: '00:30:00'
          retry: 0
          retryIntervalInSeconds: 30
          secureOutput: false
          secureInput: false
        }
        typeProperties: {
          source: {
            type: 'AzureSqlSource'
            sqlReaderQuery: transformQuery
            queryTimeout: '00:30:00'
            partitionOption: 'None'
          }
          sink: {
            type: 'AzureSqlSink'
            preCopyScript: tgtPreCopyScript
            writeBehavior: 'upsert'
            upsertSettings: {
              useTempDB: true
              keys: ['StudentId']
            }
            tableOption: 'autoCreate'
            disableMetricsCollection: false
          }
          enableStaging: false
          validateDataConsistency: true
          translator: {
            type: 'TabularTranslator'
            typeConversion: true
            typeConversionSettings: {
              allowDataTruncation: false
              treatBooleanAsNumber: false
            }
          }
        }
        inputs: [
          {
            referenceName: 'DS_StudentMarks'
            type: 'DatasetReference'
          }
        ]
        outputs: [
          {
            referenceName: 'DS_StudentMarksTransformed'
            type: 'DatasetReference'
          }
        ]
      }
    ]
    annotations: ['student-marks', 'hourly', 'schema-drift-detection']
    concurrency: 1
  }
}

// ---- Trigger: Every 1 Hour ----

resource trigger 'Microsoft.DataFactory/factories/triggers@2018-06-01' = {
  parent: dataFactory
  name: 'TR_HourlyRun'
  dependsOn: [pipeline]
  properties: {
    type: 'ScheduleTrigger'
    typeProperties: {
      recurrence: {
        frequency: 'Hour'
        interval: 1
        startTime: '2024-01-01T00:00:00Z'
        timeZone: 'UTC'
      }
    }
    pipelines: [
      {
        pipelineReference: {
          referenceName: 'PL_HourlyMarksTransfer'
          type: 'PipelineReference'
        }
        parameters: {}
      }
    ]
  }
}

// ============================================================
// LOGIC APP — EMAIL ALERT
// ============================================================

resource o365Conn 'Microsoft.Web/connections@2016-06-01' = {
  name: o365ConnName
  location: location
  tags: tags
  properties: {
    displayName: 'Office365-AlertSender'
    api: {
      id: subscriptionResourceId('Microsoft.Web/locations/managedApis', location, 'office365')
    }
    parameterValues: {}
  }
}

resource logicApp 'Microsoft.Logic/workflows@2019-05-01' = {
  name: logicAppName
  location: location
  tags: tags
  identity: { type: 'SystemAssigned' }
  properties: {
    state: 'Enabled'
    definition: {
      '$schema': 'https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#'
      contentVersion: '1.0.0.0'
      parameters: {
        '$connections': {
          defaultValue: {}
          type: 'Object'
        }
        recipientEmail: {
          defaultValue: alertEmailAddress
          type: 'String'
        }
      }
      triggers: {
        manual: {
          type: 'Request'
          kind: 'Http'
          inputs: {
            schema: {
              type: 'object'
              properties: {
                pipelineName:  { type: 'string' }
                runId:         { type: 'string' }
                timestamp:     { type: 'string' }
                errorMessage:  { type: 'string' }
                severity:      { type: 'string' }
              }
            }
          }
        }
      }
      actions: {
        Send_Alert_Email: {
          type: 'ApiConnection'
          inputs: {
            host: {
              connection: {
                name: '@parameters(\'$connections\')[\'office365\'][\'connectionId\']'
              }
            }
            method: 'post'
            path: '/v2/Mail'
            body: {
              To: '@parameters(\'recipientEmail\')'
              Subject: '[PIPELINE ALERT] Schema Drift or Failure - @{triggerBody()?[\'pipelineName\']}'
              Body: '<h2 style="color:red;">Student Marks Pipeline Failed</h2><p>The hourly data transfer pipeline has failed. This is most likely caused by a <b>schema change in the source database</b>.</p><table border="1" cellpadding="8" cellspacing="0" style="border-collapse:collapse"><tr style="background:#f2f2f2"><th>Field</th><th>Value</th></tr><tr><td><b>Pipeline</b></td><td>@{triggerBody()?[\'pipelineName\']}</td></tr><tr><td><b>Run ID</b></td><td>@{triggerBody()?[\'runId\']}</td></tr><tr><td><b>Time (UTC)</b></td><td>@{triggerBody()?[\'timestamp\']}</td></tr><tr><td><b>Error</b></td><td>@{triggerBody()?[\'errorMessage\']}</td></tr></table><br/><p><b>Common cause:</b> The source table columns have changed (e.g. Science renamed to civic/geography/history, or SocialScience renamed). Please check the source database schema and update the pipeline if needed.</p>'
              IsHtml: true
              Importance: 'High'
            }
          }
        }
      }
    }
    parameters: {
      '$connections': {
        value: {
          office365: {
            connectionId: o365Conn.id
            connectionName: 'office365'
            id: subscriptionResourceId('Microsoft.Web/locations/managedApis', location, 'office365')
          }
        }
      }
    }
  }
}

resource laDiag 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'la-diag'
  scope: logicApp
  properties: {
    workspaceId: logAnalytics.id
    logs: [
      {
        category: 'WorkflowRuntime'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
    metrics: [
      {
        category: 'AllMetrics'
        enabled: true
        retentionPolicy: { days: 0, enabled: false }
      }
    ]
  }
}

// ============================================================
// AZURE MONITOR — ACTION GROUP + ALERT RULE
// ============================================================

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = {
  name: actionGroupName
  location: 'global'
  tags: tags
  properties: {
    enabled: true
    groupShortName: 'MarksAlert'
    emailReceivers: [
      {
        name: 'AlertRecipient'
        emailAddress: alertEmailAddress
        useCommonAlertSchema: true
      }
    ]
    logicAppReceivers: [
      {
        name: 'LogicAppReceiver'
        resourceId: logicApp.id
        callbackUrl: listCallbackUrl('${logicApp.id}/triggers/manual', '2019-05-01').value
        useCommonAlertSchema: true
      }
    ]
  }
}

// Alert fires within 5 minutes of pipeline failure
resource alertRule 'Microsoft.Insights/scheduledQueryRules@2022-06-15' = {
  name: '${prefix}-pipeline-failure-alert'
  location: location
  tags: tags
  properties: {
    description: 'Fires when PL_HourlyMarksTransfer fails (schema drift or other error). Evaluates every 5 minutes.'
    severity: 1
    enabled: true
    evaluationFrequency: 'PT5M'
    windowSize: 'PT5M'
    scopes: [dataFactory.id]
    criteria: {
      allOf: [
        {
          query: 'AzureDiagnostics | where ResourceType == "FACTORIES/PIPELINES" | where status_s == "Failed" | project TimeGenerated, Resource, status_s, Message'
          timeAggregation: 'Count'
          metricMeasureColumn: null
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    actions: {
      actionGroups: [actionGroup.id]
      customProperties: {
        pipelineName: 'PL_HourlyMarksTransfer'
      }
    }
    autoMitigate: true
  }
}

// ============================================================
// OUTPUTS
// ============================================================

output sourceSqlServerFqdn   string = srcSqlServer.properties.fullyQualifiedDomainName
output sourceSqlServerName   string = srcSqlServer.name
output targetSqlServerFqdn   string = tgtSqlServer.properties.fullyQualifiedDomainName
output targetSqlServerName   string = tgtSqlServer.name
output sourceDatabaseName    string = srcDatabase.name
output targetDatabaseName    string = tgtDatabase.name
output keyVaultName          string = keyVault.name
output dataFactoryName       string = dataFactory.name
output dataFactoryPrincipalId string = dataFactory.identity.principalId
output logicAppName          string = logicApp.name
output office365ConnName     string = o365Conn.name
output actionGroupId         string = actionGroup.id
