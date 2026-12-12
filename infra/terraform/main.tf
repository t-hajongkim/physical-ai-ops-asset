terraform {
  required_version = ">= 1.6.0"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    azapi = {
      source  = "azure/azapi"
      version = "~> 2.0"
    }
  }
}

provider "azurerm" {
  features {}
}

provider "azapi" {}

resource "random_string" "suffix" {
  length  = 6
  upper   = false
  special = false
}

locals {
  name_prefix              = "${var.project_name}-${var.env}"
  effective_suffix         = var.name_suffix != "" ? var.name_suffix : random_string.suffix.result
  resolved_container_image = var.container_image != "" ? var.container_image : "${azurerm_container_registry.main.login_server}/${var.container_image_name}:${var.container_image_tag}"
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name_prefix}"
  location = var.location
}

resource "azurerm_user_assigned_identity" "ops" {
  name                = "id-${local.name_prefix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_storage_account" "raw" {
  name                            = replace("st${var.project_name}${var.env}${local.effective_suffix}", "-", "")
  resource_group_name             = azurerm_resource_group.main.name
  location                        = azurerm_resource_group.main.location
  account_tier                    = "Standard"
  account_replication_type        = var.storage_replication_type
  min_tls_version                 = "TLS1_2"
  allow_nested_items_to_be_public = false
  public_network_access_enabled   = false
  shared_access_key_enabled       = false
}

resource "azurerm_storage_container" "ops" {
  name                  = var.storage_container_name
  storage_account_id    = azurerm_storage_account.raw.id
  container_access_type = "private"
}

resource "azurerm_storage_container" "eventhub_checkpoints" {
  name                  = var.eventhub_checkpoint_container_name
  storage_account_id    = azurerm_storage_account.raw.id
  container_access_type = "private"
}

resource "azurerm_eventhub_namespace" "main" {
  name                         = "evhns-${local.name_prefix}-${local.effective_suffix}"
  location                     = azurerm_resource_group.main.location
  resource_group_name          = azurerm_resource_group.main.name
  sku                          = var.eventhub_sku
  capacity                     = 1
  local_authentication_enabled = false
}

resource "azurerm_eventhub" "ingest" {
  name              = var.eventhub_name
  namespace_id      = azurerm_eventhub_namespace.main.id
  partition_count   = var.eventhub_partition_count
  message_retention = var.eventhub_message_retention
}

data "azurerm_client_config" "current" {}

resource "azurerm_key_vault" "main" {
  name                          = "kv-${var.project_name}-${var.env}-${local.effective_suffix}"
  location                      = azurerm_resource_group.main.location
  resource_group_name           = azurerm_resource_group.main.name
  tenant_id                     = data.azurerm_client_config.current.tenant_id
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  public_network_access_enabled = false
}

resource "azurerm_container_registry" "main" {
  name                = replace("acr${var.project_name}${var.env}${local.effective_suffix}", "-", "")
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = var.acr_sku
  admin_enabled       = false
}

resource "azurerm_virtual_network" "main" {
  name                = "vnet-${local.name_prefix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  address_space       = var.vnet_address_space
}

resource "azurerm_subnet" "aca" {
  name                 = "snet-aca"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = [var.aca_subnet_prefix]

  delegation {
    name = "aca-delegation"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "private_endpoints" {
  name                              = "snet-pe"
  resource_group_name               = azurerm_resource_group.main.name
  virtual_network_name              = azurerm_virtual_network.main.name
  address_prefixes                  = [var.pe_subnet_prefix]
  private_endpoint_network_policies = "Disabled"
}

resource "azurerm_private_dns_zone" "blob" {
  name                = "privatelink.blob.core.windows.net"
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "blob" {
  name                  = "pdns-link-blob"
  resource_group_name   = azurerm_resource_group.main.name
  private_dns_zone_name = azurerm_private_dns_zone.blob.name
  virtual_network_id    = azurerm_virtual_network.main.id
}

resource "azurerm_private_endpoint" "blob" {
  name                = "pe-${azurerm_storage_account.raw.name}-blob"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  subnet_id           = azurerm_subnet.private_endpoints.id

  private_service_connection {
    name                           = "psc-blob"
    private_connection_resource_id = azurerm_storage_account.raw.id
    is_manual_connection           = false
    subresource_names              = ["blob"]
  }

  private_dns_zone_group {
    name                 = "blob-dns-zone-group"
    private_dns_zone_ids = [azurerm_private_dns_zone.blob.id]
  }
}

resource "azurerm_private_dns_zone" "kv" {
  name                = "privatelink.vaultcore.azure.net"
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "kv" {
  name                  = "pdns-link-kv"
  resource_group_name   = azurerm_resource_group.main.name
  private_dns_zone_name = azurerm_private_dns_zone.kv.name
  virtual_network_id    = azurerm_virtual_network.main.id
}

resource "azurerm_private_endpoint" "kv" {
  name                = "pe-${azurerm_key_vault.main.name}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  subnet_id           = azurerm_subnet.private_endpoints.id

  private_service_connection {
    name                           = "psc-kv"
    private_connection_resource_id = azurerm_key_vault.main.id
    is_manual_connection           = false
    subresource_names              = ["vault"]
  }

  private_dns_zone_group {
    name                 = "kv-dns-zone-group"
    private_dns_zone_ids = [azurerm_private_dns_zone.kv.id]
  }
}

resource "azurerm_role_assignment" "blob_contributor" {
  scope                = azurerm_storage_account.raw.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_user_assigned_identity.ops.principal_id
}

resource "azurerm_role_assignment" "eventhub_sender" {
  scope                = azurerm_eventhub_namespace.main.id
  role_definition_name = "Azure Event Hubs Data Sender"
  principal_id         = azurerm_user_assigned_identity.ops.principal_id
}

resource "azurerm_role_assignment" "eventhub_receiver" {
  scope                = azurerm_eventhub_namespace.main.id
  role_definition_name = "Azure Event Hubs Data Receiver"
  principal_id         = azurerm_user_assigned_identity.ops.principal_id
}

resource "azurerm_role_assignment" "kv_secrets_user" {
  scope                = azurerm_key_vault.main.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.ops.principal_id
}

resource "azurerm_role_assignment" "acr_pull" {
  scope                = azurerm_container_registry.main.id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_user_assigned_identity.ops.principal_id
}

resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${local.name_prefix}"
  location            = azurerm_resource_group.main.location
  resource_group_name = azurerm_resource_group.main.name
  sku                 = "PerGB2018"
  retention_in_days   = var.log_retention_days
}

resource "azurerm_container_app_environment" "private" {
  name                           = "cae-${local.name_prefix}-${local.effective_suffix}"
  location                       = azurerm_resource_group.main.location
  resource_group_name            = azurerm_resource_group.main.name
  log_analytics_workspace_id     = azurerm_log_analytics_workspace.main.id
  infrastructure_subnet_id       = azurerm_subnet.aca.id
  internal_load_balancer_enabled = var.aca_internal_load_balancer_enabled
}

resource "azurerm_container_app" "pipeline" {
  name                         = "ca-${local.name_prefix}-worker"
  container_app_environment_id = azurerm_container_app_environment.private.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ops.id]
  }

  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.ops.id
  }

  ingress {
    external_enabled = var.dashboard_external_ingress
    target_port      = 8000
    transport        = "auto"

    traffic_weight {
      percentage      = 100
      latest_revision = true
    }
  }

  secret {
    name                = "anthropic-api-key"
    key_vault_secret_id = "${azurerm_key_vault.main.vault_uri}secrets/${var.anthropic_key_secret_name}"
    identity            = azurerm_user_assigned_identity.ops.id
  }

  dynamic "secret" {
    for_each = var.enable_dashboard_auth ? [1] : []
    content {
      name                = "entra-client-secret"
      key_vault_secret_id = "${azurerm_key_vault.main.vault_uri}secrets/${var.dashboard_auth_client_secret_name}"
      identity            = azurerm_user_assigned_identity.ops.id
    }
  }

  template {
    min_replicas = var.min_replicas
    max_replicas = var.max_replicas

    container {
      name   = "physical-ai-ops"
      image  = local.resolved_container_image
      cpu    = var.container_cpu
      memory = var.container_memory

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.ops.client_id
      }
      env {
        name  = "AZURE_STORAGE_ACCOUNT_URL"
        value = azurerm_storage_account.raw.primary_blob_endpoint
      }
      env {
        name  = "AZURE_STORAGE_CONTAINER"
        value = azurerm_storage_container.ops.name
      }
      env {
        name  = "AZURE_EVENTHUB_NAMESPACE"
        value = "${azurerm_eventhub_namespace.main.name}.servicebus.windows.net"
      }
      env {
        name  = "AZURE_EVENTHUB_NAME"
        value = azurerm_eventhub.ingest.name
      }
      env {
        name        = "ANTHROPIC_API_KEY"
        secret_name = "anthropic-api-key"
      }
    }
  }

  depends_on = [
    azurerm_role_assignment.blob_contributor,
    azurerm_role_assignment.eventhub_sender,
    azurerm_role_assignment.eventhub_receiver,
    azurerm_role_assignment.kv_secrets_user,
    azurerm_role_assignment.acr_pull,
    azurerm_private_endpoint.blob,
    azurerm_private_endpoint.kv,
  ]
}

resource "azurerm_container_app" "eventhub_worker" {
  count                        = var.enable_eventhub_worker ? 1 : 0
  name                         = "ca-${local.name_prefix}-eh-worker"
  container_app_environment_id = azurerm_container_app_environment.private.id
  resource_group_name          = azurerm_resource_group.main.name
  revision_mode                = "Single"

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.ops.id]
  }

  registry {
    server   = azurerm_container_registry.main.login_server
    identity = azurerm_user_assigned_identity.ops.id
  }

  secret {
    name                = "anthropic-api-key"
    key_vault_secret_id = "${azurerm_key_vault.main.vault_uri}secrets/${var.anthropic_key_secret_name}"
    identity            = azurerm_user_assigned_identity.ops.id
  }

  template {
    min_replicas = var.worker_min_replicas
    max_replicas = var.worker_max_replicas

    container {
      name   = "eventhub-worker"
      image  = local.resolved_container_image
      cpu    = var.worker_cpu
      memory = var.worker_memory
      command = [
        "python",
        "-m",
        "physical_ai_ops.worker.eventhub_worker",
        "--diagnostics",
        var.worker_diagnostics_mode,
        "--model-config",
        var.worker_model_config,
        "--prescription-config",
        var.worker_prescription_config,
      ]

      env {
        name  = "AZURE_CLIENT_ID"
        value = azurerm_user_assigned_identity.ops.client_id
      }
      env {
        name  = "AZURE_STORAGE_ACCOUNT_URL"
        value = azurerm_storage_account.raw.primary_blob_endpoint
      }
      env {
        name  = "AZURE_STORAGE_CONTAINER"
        value = azurerm_storage_container.ops.name
      }
      env {
        name  = "AZURE_EVENTHUB_NAMESPACE"
        value = "${azurerm_eventhub_namespace.main.name}.servicebus.windows.net"
      }
      env {
        name  = "AZURE_EVENTHUB_NAME"
        value = azurerm_eventhub.ingest.name
      }
      env {
        name  = "AZURE_EVENTHUB_CHECKPOINT_CONTAINER"
        value = azurerm_storage_container.eventhub_checkpoints.name
      }
      env {
        name        = "ANTHROPIC_API_KEY"
        secret_name = "anthropic-api-key"
      }
    }
  }

  depends_on = [
    azurerm_role_assignment.blob_contributor,
    azurerm_role_assignment.eventhub_receiver,
    azurerm_role_assignment.kv_secrets_user,
    azurerm_role_assignment.acr_pull,
    azurerm_private_endpoint.blob,
    azurerm_private_endpoint.kv,
  ]
}

resource "azapi_resource" "dashboard_auth" {
  count     = var.enable_dashboard_auth ? 1 : 0
  type      = "Microsoft.App/containerApps/authConfigs@2024-03-01"
  name      = "current"
  parent_id = azurerm_container_app.pipeline.id

  body = {
    properties = {
      platform = {
        enabled = true
      }
      globalValidation = {
        unauthenticatedClientAction = "RedirectToLoginPage"
        excludedPaths               = ["/api/health"]
      }
      identityProviders = {
        azureActiveDirectory = {
          enabled = true
          registration = {
            openIdIssuer             = "https://sts.windows.net/${var.dashboard_auth_tenant_id != "" ? var.dashboard_auth_tenant_id : data.azurerm_client_config.current.tenant_id}/v2.0"
            clientId                 = var.dashboard_auth_client_id
            clientSecretSettingName  = "entra-client-secret"
          }
        }
      }
    }
  }
}
