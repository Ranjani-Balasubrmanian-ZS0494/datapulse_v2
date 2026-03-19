###############################################################################
# Self-Healing Pipeline — Azure Infrastructure
#
# Provisions:
#   - Resource Group
#   - Service Bus Namespace + 6 queues
#   - Storage Account (ADLS Gen2, hierarchical_namespace = true)
#   - Storage containers (incident-docs, incident-state, audit-logs, hil, config)
#   - Linux Function App (all agents as Azure Functions)
#   - Key Vault + secrets (OPENAI_API_KEY, SERVICEBUS_CONN, ADLS_KEY)
#   - Application Insights
#
# What this does NOT provision:
#   ADF, Event Hubs, Cosmos DB, Logic Apps, Azure Purview
###############################################################################

terraform {
  required_version = ">= 1.5"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 3.90"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.5"
    }
  }
}

provider "azurerm" {
  features {
    key_vault {
      purge_soft_delete_on_destroy    = true
      recover_soft_deleted_key_vaults = true
    }
  }
}

###############################################################################
# Variables
###############################################################################

variable "location" {
  description = "Azure region for all resources"
  type        = string
  default     = "eastus"
}

variable "environment" {
  description = "Environment tag (dev | staging | prod)"
  type        = string
  default     = "dev"
}

variable "project_name" {
  description = "Short project identifier (used in resource names)"
  type        = string
  default     = "selfheal"
}

variable "openai_api_key" {
  description = "OpenAI API key stored in Key Vault"
  type        = string
  sensitive   = true
}

variable "databricks_token" {
  description = "Databricks personal access token"
  type        = string
  sensitive   = true
}

variable "databricks_host" {
  description = "Databricks workspace URL"
  type        = string
}

variable "teams_webhook_url" {
  description = "Microsoft Teams incoming webhook URL for HIL notifications"
  type        = string
  sensitive   = true
}

variable "hil_base_url" {
  description = "Base URL for the Azure Function App (used in HIL approve/reject links)"
  type        = string
  default     = ""
}

###############################################################################
# Locals
###############################################################################

locals {
  prefix = "${var.project_name}-${var.environment}"
  tags = {
    project     = var.project_name
    environment = var.environment
    managed_by  = "terraform"
  }

  # Service Bus queue definitions
  sb_queues = [
    "incident-created",
    "fusion-done",
    "rca-done",
    "playbook-done",
    "dq-done",
    "escalations",
  ]

  # ADLS container definitions
  adls_containers = [
    "incident-docs",
    "incident-state",
    "audit-logs",
    "hil",
    "config",
  ]
}

###############################################################################
# Random suffix (ensures globally unique names)
###############################################################################

resource "random_string" "suffix" {
  length  = 6
  special = false
  upper   = false
}

###############################################################################
# Resource Group
###############################################################################

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.prefix}-${random_string.suffix.result}"
  location = var.location
  tags     = local.tags
}

###############################################################################
# Application Insights
###############################################################################

resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${local.prefix}-${random_string.suffix.result}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = 30
  tags                = local.tags
}

resource "azurerm_application_insights" "main" {
  name                = "appi-${local.prefix}-${random_string.suffix.result}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  workspace_id        = azurerm_log_analytics_workspace.main.id
  application_type    = "web"
  tags                = local.tags
}

###############################################################################
# Service Bus Namespace + Queues
###############################################################################

resource "azurerm_servicebus_namespace" "main" {
  name                = "sb-${local.prefix}-${random_string.suffix.result}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "Standard"
  tags                = local.tags
}

resource "azurerm_servicebus_queue" "queues" {
  for_each     = toset(local.sb_queues)
  name         = each.value
  namespace_id = azurerm_servicebus_namespace.main.id

  max_delivery_count        = 10
  lock_duration             = "PT1M"
  message_ttl               = "P14D"
  dead_lettering_on_message_expiration = true
}

###############################################################################
# ADLS Gen2 Storage Account + Containers
###############################################################################

resource "azurerm_storage_account" "adls" {
  name                     = "st${replace(local.prefix, "-", "")}${random_string.suffix.result}"
  resource_group_name      = azurerm_resource_group.main.name
  location                 = azurerm_resource_group.main.location
  account_tier             = "Standard"
  account_replication_type = "LRS"
  account_kind             = "StorageV2"

  # Required for ADLS Gen2
  is_hns_enabled = true

  blob_properties {
    versioning_enabled = true
    delete_retention_policy {
      days = 7
    }
  }

  tags = local.tags
}

resource "azurerm_storage_data_lake_gen2_filesystem" "containers" {
  for_each           = toset(local.adls_containers)
  name               = each.value
  storage_account_id = azurerm_storage_account.adls.id
}

###############################################################################
# Key Vault
###############################################################################

data "azurerm_client_config" "current" {}

resource "azurerm_key_vault" "main" {
  name                        = "kv-${local.prefix}-${random_string.suffix.result}"
  location                    = azurerm_resource_group.main.location
  resource_group_name         = azurerm_resource_group.main.name
  enabled_for_disk_encryption = false
  tenant_id                   = data.azurerm_client_config.current.tenant_id
  soft_delete_retention_days  = 7
  purge_protection_enabled    = false
  sku_name                    = "standard"
  tags                        = local.tags

  access_policy {
    tenant_id = data.azurerm_client_config.current.tenant_id
    object_id = data.azurerm_client_config.current.object_id

    secret_permissions = ["Get", "List", "Set", "Delete", "Purge", "Recover"]
  }

  # Function App managed identity access (added after function app is created)
  access_policy {
    tenant_id = data.azurerm_client_config.current.tenant_id
    object_id = azurerm_linux_function_app.main.identity[0].principal_id

    secret_permissions = ["Get", "List"]
  }
}

resource "azurerm_key_vault_secret" "openai_api_key" {
  name         = "openai-api-key"
  value        = var.openai_api_key
  key_vault_id = azurerm_key_vault.main.id
}

resource "azurerm_key_vault_secret" "servicebus_conn" {
  name         = "servicebus-connection"
  value        = azurerm_servicebus_namespace.main.default_primary_connection_string
  key_vault_id = azurerm_key_vault.main.id
}

resource "azurerm_key_vault_secret" "adls_key" {
  name         = "adls-account-key"
  value        = azurerm_storage_account.adls.primary_access_key
  key_vault_id = azurerm_key_vault.main.id
}

resource "azurerm_key_vault_secret" "databricks_token" {
  name         = "databricks-token"
  value        = var.databricks_token
  key_vault_id = azurerm_key_vault.main.id
}

resource "azurerm_key_vault_secret" "teams_webhook" {
  name         = "teams-webhook-url"
  value        = var.teams_webhook_url
  key_vault_id = azurerm_key_vault.main.id
}

###############################################################################
# Function App
###############################################################################

resource "azurerm_service_plan" "main" {
  name                = "asp-${local.prefix}-${random_string.suffix.result}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  os_type             = "Linux"
  sku_name            = "Y1"   # Consumption plan
  tags                = local.tags
}

# Storage account for Function App runtime
resource "azurerm_storage_account" "func_storage" {
  name                     = "stfunc${replace(local.prefix, "-", "")}${random_string.suffix.result}"
  resource_group_name      = azurerm_resource_group.main.name
  location                 = azurerm_resource_group.main.location
  account_tier             = "Standard"
  account_replication_type = "LRS"
  tags                     = local.tags
}

resource "azurerm_linux_function_app" "main" {
  name                = "func-${local.prefix}-${random_string.suffix.result}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location

  storage_account_name       = azurerm_storage_account.func_storage.name
  storage_account_access_key = azurerm_storage_account.func_storage.primary_access_key
  service_plan_id            = azurerm_service_plan.main.id

  identity {
    type = "SystemAssigned"
  }

  site_config {
    application_stack {
      python_version = "3.11"
    }

    application_insights_connection_string = azurerm_application_insights.main.connection_string
    application_insights_key               = azurerm_application_insights.main.instrumentation_key
  }

  app_settings = {
    # Runtime settings
    FUNCTIONS_WORKER_RUNTIME = "python"
    WEBSITE_RUN_FROM_PACKAGE = "1"

    # Secrets from Key Vault (Key Vault references)
    OPENAI_API_KEY = "@Microsoft.KeyVault(SecretUri=${azurerm_key_vault_secret.openai_api_key.versionless_id})"
    AZURE_SERVICEBUS_CONNECTION_STRING = "@Microsoft.KeyVault(SecretUri=${azurerm_key_vault_secret.servicebus_conn.versionless_id})"
    AZURE_ADLS_ACCOUNT_KEY = "@Microsoft.KeyVault(SecretUri=${azurerm_key_vault_secret.adls_key.versionless_id})"
    DATABRICKS_TOKEN = "@Microsoft.KeyVault(SecretUri=${azurerm_key_vault_secret.databricks_token.versionless_id})"
    TEAMS_WEBHOOK_URL = "@Microsoft.KeyVault(SecretUri=${azurerm_key_vault_secret.teams_webhook.versionless_id})"

    # Non-sensitive config
    OPENAI_MODEL                       = "gpt-4o"
    AZURE_ADLS_ACCOUNT_NAME            = azurerm_storage_account.adls.name
    AZURE_ADLS_FILESYSTEM              = "incident-docs"
    DATABRICKS_HOST                    = var.databricks_host
    HIL_BASE_URL                       = var.hil_base_url != "" ? var.hil_base_url : "https://func-${local.prefix}-${random_string.suffix.result}.azurewebsites.net"
    SLO_CATCHUP_HOURS                  = "4"
    RCA_CONFIDENCE_THRESHOLD           = "0.75"

    # Application Insights
    APPLICATIONINSIGHTS_CONNECTION_STRING = azurerm_application_insights.main.connection_string
  }

  tags = local.tags
}

###############################################################################
# RBAC: Function App → Service Bus (Data Owner)
###############################################################################

resource "azurerm_role_assignment" "func_sb" {
  scope                = azurerm_servicebus_namespace.main.id
  role_definition_name = "Azure Service Bus Data Owner"
  principal_id         = azurerm_linux_function_app.main.identity[0].principal_id
}

###############################################################################
# RBAC: Function App → ADLS (Storage Blob Data Contributor)
###############################################################################

resource "azurerm_role_assignment" "func_adls" {
  scope                = azurerm_storage_account.adls.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_linux_function_app.main.identity[0].principal_id
}

###############################################################################
# Outputs
###############################################################################

output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "function_app_name" {
  value = azurerm_linux_function_app.main.name
}

output "function_app_url" {
  value = "https://${azurerm_linux_function_app.main.default_hostname}"
}

output "servicebus_namespace" {
  value = azurerm_servicebus_namespace.main.name
}

output "adls_account_name" {
  value = azurerm_storage_account.adls.name
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "application_insights_name" {
  value = azurerm_application_insights.main.name
}

output "servicebus_connection_string" {
  value     = azurerm_servicebus_namespace.main.default_primary_connection_string
  sensitive = true
}
