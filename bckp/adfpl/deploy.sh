#!/usr/bin/env bash
# =============================================================
# deploy.sh - Production Fintech Data Pipeline Deployment
# =============================================================
# Requires ONLY: an Azure account + a resource group.
# Creates everything else (SQL Servers, DBs, ADF, KV, etc.)
#
# Usage:
#   chmod +x deploy.sh
#   ./deploy.sh [--validate-only] [--what-if]
# =============================================================

set -euo pipefail

# ---- Colours ----
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
log()    { echo -e "${CYAN}[INFO]${NC}  $*"; }
warn()   { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()  { echo -e "${RED}[ERROR]${NC} $*" >&2; }
success(){ echo -e "${GREEN}[OK]${NC}    $*"; }

# ---- Config ----
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BICEP_FILE="${SCRIPT_DIR}/main.bicep"
DEPLOYMENT_NAME="fintech-pipeline-$(date +%Y%m%d%H%M%S)"

RESOURCE_GROUP="${RESOURCE_GROUP:-}"
LOCATION="${LOCATION:-}"
SUBSCRIPTION_ID="${SUBSCRIPTION_ID:-}"
VALIDATE_ONLY=false
WHAT_IF=false

# ---- Argument Parsing ----
while [[ $# -gt 0 ]]; do
  case "$1" in
    --validate-only) VALIDATE_ONLY=true; shift ;;
    --what-if)       WHAT_IF=true; shift ;;
    --rg)            RESOURCE_GROUP="$2"; shift 2 ;;
    --location)      LOCATION="$2"; shift 2 ;;
    --subscription)  SUBSCRIPTION_ID="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--validate-only] [--what-if] [--rg RG] [--location LOC] [--subscription SUB_ID]"
      exit 0 ;;
    *) error "Unknown argument: $1"; exit 1 ;;
  esac
done

# ---- Prerequisites ----
check_prerequisites() {
  log "Checking prerequisites..."

  if ! command -v az &>/dev/null; then
    error "Azure CLI not installed. See: https://docs.microsoft.com/en-us/cli/azure/install-azure-cli"
    exit 1
  fi
  log "Azure CLI: $(az version --query '"azure-cli"' -o tsv)"

  log "Ensuring Bicep CLI is up to date..."
  az bicep install 2>/dev/null || az bicep upgrade 2>/dev/null || true

  if ! command -v jq &>/dev/null; then
    error "jq is not installed. Install with: brew install jq  OR  apt-get install jq"
    exit 1
  fi

  if ! az account show &>/dev/null; then
    error "Not logged in. Run: az login"
    exit 1
  fi

  success "Prerequisites OK."
}

set_subscription() {
  if [[ -n "${SUBSCRIPTION_ID}" ]]; then
    az account set --subscription "${SUBSCRIPTION_ID}"
  fi
  CURRENT_SUB=$(az account show --query id -o tsv)
  CURRENT_SUB_NAME=$(az account show --query name -o tsv)
  log "Subscription: ${CURRENT_SUB_NAME} (${CURRENT_SUB})"
}

prompt_if_missing() {
  local var_name="$1" prompt_text="$2"
  if [[ -z "${!var_name}" ]]; then
    read -rp "${prompt_text}: " input_val
    eval "${var_name}='${input_val}'"
  fi
}

collect_parameters() {
  log "Collecting deployment parameters..."
  echo ""

  prompt_if_missing RESOURCE_GROUP "Resource group name (will be created if missing)"
  prompt_if_missing LOCATION       "Azure region (e.g. eastus, westeurope)"

  echo ""
  log "Source SQL Server credentials (new server will be created):"
  read -rp  "  Source SQL admin username: "       SOURCE_SQL_USER
  read -rsp "  Source SQL admin password (min 12 chars): " SOURCE_SQL_PASS; echo
  read -rp  "  Source Database name [SourceDB]: " SOURCE_DB
  SOURCE_DB="${SOURCE_DB:-SourceDB}"
  read -rp  "  Source table name [dbo.SourceTable]: " SOURCE_TABLE
  SOURCE_TABLE="${SOURCE_TABLE:-dbo.SourceTable}"

  echo ""
  log "Target SQL Server credentials (new server will be created):"
  read -rp  "  Target SQL admin username: "       TARGET_SQL_USER
  read -rsp "  Target SQL admin password (min 12 chars): " TARGET_SQL_PASS; echo
  read -rp  "  Target Database name [TargetDB]: " TARGET_DB
  TARGET_DB="${TARGET_DB:-TargetDB}"
  read -rp  "  Target table name [dbo.TargetTable]: " TARGET_TABLE
  TARGET_TABLE="${TARGET_TABLE:-dbo.TargetTable}"

  echo ""
  read -rp  "Alert email address: " ALERT_EMAIL

  echo ""
  success "Parameters collected."
}

ensure_resource_group() {
  log "Ensuring resource group '${RESOURCE_GROUP}' exists in '${LOCATION}'..."
  az group create --name "${RESOURCE_GROUP}" --location "${LOCATION}" --output none
  success "Resource group ready."
}

build_params() {
  # Build inline parameter string for az deployment commands
  PARAMS=(
    "location=${LOCATION}"
    "sourceSqlAdminUsername=${SOURCE_SQL_USER}"
    "sourceSqlAdminPassword=${SOURCE_SQL_PASS}"
    "sourceSqlDatabaseName=${SOURCE_DB}"
    "sourceTableName=${SOURCE_TABLE}"
    "targetSqlAdminUsername=${TARGET_SQL_USER}"
    "targetSqlAdminPassword=${TARGET_SQL_PASS}"
    "targetSqlDatabaseName=${TARGET_DB}"
    "targetTableName=${TARGET_TABLE}"
    "alertEmailAddress=${ALERT_EMAIL}"
  )
}

validate_bicep() {
  log "Validating Bicep template..."
  az deployment group validate \
    --resource-group "${RESOURCE_GROUP}" \
    --name "${DEPLOYMENT_NAME}-validate" \
    --template-file "${BICEP_FILE}" \
    --parameters "${PARAMS[@]}" \
    --output none
  success "Validation passed."
}

what_if_deployment() {
  log "Running what-if analysis..."
  az deployment group what-if \
    --resource-group "${RESOURCE_GROUP}" \
    --name "${DEPLOYMENT_NAME}-whatif" \
    --template-file "${BICEP_FILE}" \
    --parameters "${PARAMS[@]}"
}

deploy() {
  log "Starting deployment: ${DEPLOYMENT_NAME}"
  echo ""

  DEPLOY_OUTPUT=$(az deployment group create \
    --resource-group "${RESOURCE_GROUP}" \
    --name "${DEPLOYMENT_NAME}" \
    --template-file "${BICEP_FILE}" \
    --parameters "${PARAMS[@]}" \
    --output json)

  success "Deployment complete."

  # Extract outputs
  SRC_FQDN=$(echo "${DEPLOY_OUTPUT}"   | jq -r '.properties.outputs.sourceSqlServerFqdn.value')
  TGT_FQDN=$(echo "${DEPLOY_OUTPUT}"   | jq -r '.properties.outputs.targetSqlServerFqdn.value')
  SRC_DB=$(echo "${DEPLOY_OUTPUT}"     | jq -r '.properties.outputs.sourceSqlDatabaseName.value')
  TGT_DB=$(echo "${DEPLOY_OUTPUT}"     | jq -r '.properties.outputs.targetSqlDatabaseName.value')
  KV_NAME=$(echo "${DEPLOY_OUTPUT}"    | jq -r '.properties.outputs.keyVaultName.value')
  ADF_NAME=$(echo "${DEPLOY_OUTPUT}"   | jq -r '.properties.outputs.dataFactoryName.value')
  ADF_PRINCIPAL=$(echo "${DEPLOY_OUTPUT}" | jq -r '.properties.outputs.dataFactoryPrincipalId.value')
  LOGIC_APP_NAME=$(echo "${DEPLOY_OUTPUT}" | jq -r '.properties.outputs.logicAppAlertName.value')
  OFFICE365_CONN=$(echo "${DEPLOY_OUTPUT}" | jq -r '.properties.outputs.office365ConnectionName.value')

  echo ""
  echo "============================================================"
  echo " DEPLOYMENT OUTPUTS"
  echo "============================================================"
  echo " Source SQL Server:      ${SRC_FQDN}"
  echo " Source SQL Database:    ${SRC_DB}"
  echo " Target SQL Server:      ${TGT_FQDN}"
  echo " Target SQL Database:    ${TGT_DB}"
  echo " Key Vault:              ${KV_NAME}"
  echo " Data Factory:           ${ADF_NAME}"
  echo " ADF Managed Identity:   ${ADF_PRINCIPAL}"
  echo " Logic App:              ${LOGIC_APP_NAME}"
  echo " Office365 Connection:   ${OFFICE365_CONN}"
  echo "============================================================"
  echo ""
}

post_deploy_steps() {
  log "Running post-deployment configuration..."

  log "Starting ADF trigger 'TR_HourlyRun'..."
  az datafactory trigger start \
    --resource-group "${RESOURCE_GROUP}" \
    --factory-name "${ADF_NAME}" \
    --trigger-name "TR_HourlyRun" \
    --output none
  success "ADF trigger started. Pipeline will run every hour."

  echo ""
  warn "==================================================================="
  warn " MANUAL ACTION REQUIRED: Authorize Office365 API Connection"
  warn "==================================================================="
  warn " 1. Open Azure Portal -> Resource Groups -> ${RESOURCE_GROUP}"
  warn " 2. Find API Connection: ${OFFICE365_CONN}"
  warn " 3. Click 'Edit API connection' -> 'Authorize'"
  warn " 4. Sign in with the Office365 account that will send alert emails"
  warn " 5. Click 'Save'"
  warn "==================================================================="
  echo ""
  success "Post-deployment steps complete."
}

offer_manual_test() {
  echo ""
  read -rp "Run a manual pipeline test now? [y/N]: " RUN_TEST
  if [[ "${RUN_TEST,,}" == "y" ]]; then
    log "Triggering manual pipeline run..."
    RUN_ID=$(az datafactory pipeline create-run \
      --resource-group "${RESOURCE_GROUP}" \
      --factory-name "${ADF_NAME}" \
      --pipeline-name "PL_HourlyDataCopy" \
      --query runId -o tsv)
    success "Pipeline triggered. Run ID: ${RUN_ID}"
    log "Monitor: https://adf.azure.com (open Monitor -> Pipeline runs)"
  fi
}

# ---- Main ----
main() {
  echo ""
  echo "============================================================"
  echo " Fintech Data Pipeline - Full Azure Deployment"
  echo " (Creates SQL Servers, Databases, ADF, KV, Alerts)"
  echo "============================================================"
  echo ""

  check_prerequisites
  set_subscription
  collect_parameters
  ensure_resource_group
  build_params
  validate_bicep

  if [[ "${VALIDATE_ONLY}" == "true" ]]; then
    success "Validation-only mode. Done."; exit 0
  fi

  if [[ "${WHAT_IF}" == "true" ]]; then
    what_if_deployment; exit 0
  fi

  deploy
  post_deploy_steps
  offer_manual_test

  echo ""
  success "All done. Your fintech pipeline is live and running every hour."
  echo ""
}

main "$@"
