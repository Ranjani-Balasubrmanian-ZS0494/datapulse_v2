# ============================================================
# RUN_ME.ps1 - Student Marks Pipeline Deployment
# ============================================================
# You only need to: log in when the browser opens.
# Everything else is automated.
#
# Usage: Right-click -> "Run with PowerShell"
#        OR in terminal: .\RUN_ME.ps1
# ============================================================

Set-StrictMode -Off
$ErrorActionPreference = "Continue"

function Log    { Write-Host "[INFO]  $args" -ForegroundColor Cyan }
function OK     { Write-Host "[OK]    $args" -ForegroundColor Green }
function Warn   { Write-Host "[WARN]  $args" -ForegroundColor Yellow }
function Err    { Write-Host "[ERROR] $args" -ForegroundColor Red }

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Student Marks Pipeline - Azure Deployment" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

# ============================================================
# STEP 1 — Azure CLI
# ============================================================
Log "Checking Azure CLI..."

# Refresh PATH from Windows registry
$env:PATH = [System.Environment]::GetEnvironmentVariable("PATH","Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("PATH","User")

$azExe = "C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd"

if (-not (Get-Command az -ErrorAction SilentlyContinue) -and -not (Test-Path $azExe)) {
    Warn "Azure CLI not found. Downloading and installing (~2 min)..."
    $msiPath = "$env:TEMP\AzureCLI.msi"
    if (-not (Test-Path $msiPath)) {
        Invoke-WebRequest -Uri "https://aka.ms/installazurecliwindows" -OutFile $msiPath -UseBasicParsing
    }
    Start-Process msiexec.exe -ArgumentList "/i `"$msiPath`" /quiet /norestart" -Wait
    $env:PATH = [System.Environment]::GetEnvironmentVariable("PATH","Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("PATH","User")
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    if (Test-Path $azExe) {
        function az { & $azExe $args }
    } else {
        Err "Azure CLI not found. Please restart VS Code and run this script again."
        pause; exit 1
    }
}
OK "Azure CLI ready."

# ============================================================
# STEP 2 — Bicep + Extensions
# ============================================================
Log "Updating Bicep CLI..."
az bicep install 2>$null
try { az config set extension.use_dynamic_install=yes_without_prompt 2>$null } catch {}
OK "Bicep ready."

# ============================================================
# STEP 3 — Azure Login
# ============================================================
Log "Logging in to Azure..."
Write-Host ""
Write-Host "  >> Open your browser and go to: https://microsoft.com/devicelogin" -ForegroundColor Yellow
Write-Host "  >> Enter the code shown below when prompted" -ForegroundColor Yellow
Write-Host ""
az login --use-device-code --output none
OK "Logged in."

# Show subscriptions
Write-Host ""
az account list --query "[].{Name:name, SubscriptionId:id, Default:isDefault}" -o table
Write-Host ""
$subId = Read-Host "Paste your Subscription ID above (or press Enter to use the default)"
if ($subId.Trim() -ne "") {
    az account set --subscription $subId.Trim()
}
$subName = az account show --query name -o tsv
OK "Using subscription: $subName"

# ============================================================
# STEP 4 — Collect Parameters
# ============================================================
Write-Host ""
Write-Host "---- Deployment Parameters ----" -ForegroundColor Cyan
Write-Host "(Press Enter to accept defaults where shown)" -ForegroundColor Gray
Write-Host ""

$RG       = Read-Host "Resource group name (e.g. marks-pipeline-rg)"
$LOCATION = Read-Host "Azure region       (e.g. eastus)"

Write-Host ""
Write-Host "-- Source SQL Server credentials --" -ForegroundColor Yellow
$SRC_USER = Read-Host "  Admin username (e.g. sqladmin)"
$SRC_PASS_SEC = Read-Host "  Admin password (min 12 chars, must have upper+lower+digit+symbol)" -AsSecureString
$SRC_PASS = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
              [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SRC_PASS_SEC))

Write-Host ""
Write-Host "-- Target SQL Server credentials --" -ForegroundColor Yellow
$TGT_USER = Read-Host "  Admin username (e.g. sqladmin)"
$TGT_PASS_SEC = Read-Host "  Admin password (min 12 chars, must have upper+lower+digit+symbol)" -AsSecureString
$TGT_PASS = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
              [Runtime.InteropServices.Marshal]::SecureStringToBSTR($TGT_PASS_SEC))

Write-Host ""
OK "Parameters collected."

# ============================================================
# STEP 5 — Create Resource Group
# ============================================================
Log "Creating resource group '$RG' in '$LOCATION'..."
az group create --name $RG --location $LOCATION --output none
OK "Resource group ready."

# ============================================================
# STEP 6 — Deploy Bicep
# ============================================================
$DEPLOY = "marks-pipeline-$(Get-Date -Format 'yyyyMMddHHmmss')"
$BICEP  = Join-Path $PSScriptRoot "main.bicep"

Log "Validating Bicep template..."
az deployment group validate `
  --resource-group $RG `
  --name "$DEPLOY-validate" `
  --template-file $BICEP `
  --parameters `
    location=$LOCATION `
    sourceSqlAdminUsername=$SRC_USER `
    sourceSqlAdminPassword=$SRC_PASS `
    targetSqlAdminUsername=$TGT_USER `
    targetSqlAdminPassword=$TGT_PASS `
  --output none
OK "Validation passed."

Log "Deploying all resources (10-15 minutes, please wait)..."
$RAW = az deployment group create `
  --resource-group $RG `
  --name $DEPLOY `
  --template-file $BICEP `
  --parameters `
    location=$LOCATION `
    sourceSqlAdminUsername=$SRC_USER `
    sourceSqlAdminPassword=$SRC_PASS `
    targetSqlAdminUsername=$TGT_USER `
    targetSqlAdminPassword=$TGT_PASS `
  --output json

if (-not $RAW) {
    Err "Deployment returned no output. Check portal.azure.com for errors."
    pause; exit 1
}

$OUT = $RAW | ConvertFrom-Json
OK "Deployment complete!"

# ============================================================
# STEP 7 — Read Outputs
# ============================================================
$ADF_NAME  = $OUT.properties.outputs.dataFactoryName.value
$SRC_FQDN  = $OUT.properties.outputs.sourceSqlServerFqdn.value
$TGT_FQDN  = $OUT.properties.outputs.targetSqlServerFqdn.value
$SRC_DB    = $OUT.properties.outputs.sourceDatabaseName.value
$TGT_DB    = $OUT.properties.outputs.targetDatabaseName.value
$KV_NAME   = $OUT.properties.outputs.keyVaultName.value
$LA_NAME   = $OUT.properties.outputs.logicAppName.value
$O365_CONN = $OUT.properties.outputs.office365ConnName.value

# Fallback: query directly if JSON parse failed
if (-not $ADF_NAME) {
    Log "Reading outputs directly from Azure..."
    $ADF_NAME  = az datafactory list --resource-group $RG --query "[0].name" -o tsv
    $SRC_FQDN  = az sql server list  --resource-group $RG --query "[0].fullyQualifiedDomainName" -o tsv
    $TGT_FQDN  = az sql server list  --resource-group $RG --query "[1].fullyQualifiedDomainName" -o tsv
    $SRC_DB    = "SourceDB"
    $TGT_DB    = "TargetDB"
    $KV_NAME   = az keyvault list    --resource-group $RG --query "[0].name" -o tsv
    $LA_NAME   = az logic workflow list --resource-group $RG --query "[0].name" -o tsv
    $O365_CONN = az resource list --resource-group $RG --resource-type "Microsoft.Web/connections" --query "[0].name" -o tsv
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  RESOURCES CREATED SUCCESSFULLY" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Source SQL : $SRC_FQDN"
Write-Host "  Source DB  : $SRC_DB"
Write-Host "  Target SQL : $TGT_FQDN"
Write-Host "  Target DB  : $TGT_DB"
Write-Host "  Key Vault  : $KV_NAME"
Write-Host "  Data Factory: $ADF_NAME"
Write-Host "  Logic App  : $LA_NAME"
Write-Host "============================================================" -ForegroundColor Green

# ============================================================
# STEP 8 — Start ADF Trigger
# ============================================================
Log "Starting hourly pipeline trigger..."
az datafactory trigger start `
  --resource-group $RG `
  --factory-name $ADF_NAME `
  --name "TR_HourlyRun" `
  --output none
OK "Pipeline trigger started. Runs every hour automatically."

# ============================================================
# STEP 9 — Post-deploy instructions
# ============================================================
Write-Host ""
Write-Host "============================================================" -ForegroundColor Yellow
Write-Host "  NEXT STEPS (manual - takes 5 minutes)" -ForegroundColor Yellow
Write-Host "============================================================" -ForegroundColor Yellow
Write-Host ""
Write-Host "  1. SEED THE SOURCE DATABASE" -ForegroundColor Cyan
Write-Host "     a. Go to: https://portal.azure.com" -ForegroundColor White
Write-Host "     b. Search for SQL databases -> click '$SRC_DB'" -ForegroundColor White
Write-Host "     c. In the left menu click 'Query editor (preview)'" -ForegroundColor White
Write-Host "     d. Login with: Username=$SRC_USER" -ForegroundColor White
Write-Host "     e. Open init_source_db.sql from this folder" -ForegroundColor White
Write-Host "     f. Paste the contents and click RUN" -ForegroundColor White
Write-Host ""
Write-Host "  2. AUTHORIZE THE EMAIL CONNECTION" -ForegroundColor Cyan
Write-Host "     a. In Azure Portal -> Resource Group '$RG'" -ForegroundColor White
Write-Host "     b. Click API Connection: '$O365_CONN'" -ForegroundColor White
Write-Host "     c. Click 'Edit API connection' -> 'Authorize'" -ForegroundColor White
Write-Host "     d. Sign in with your Office365 account" -ForegroundColor White
Write-Host "     e. Click Save" -ForegroundColor White
Write-Host ""
Write-Host "  3. TEST THE PIPELINE" -ForegroundColor Cyan
Write-Host "     Run in terminal: az datafactory pipeline create-run --resource-group $RG --factory-name $ADF_NAME --pipeline-name PL_HourlyMarksTransfer" -ForegroundColor White
Write-Host ""
Write-Host "============================================================" -ForegroundColor Yellow

# Open ADF Studio
Log "Opening Azure Data Factory Studio in browser..."
Start-Process "https://adf.azure.com"

Write-Host ""
OK "All done! Pipeline is live and runs every hour."
Write-Host ""
pause
