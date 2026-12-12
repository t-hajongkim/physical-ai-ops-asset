output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "storage_account_blob_endpoint" {
  value = azurerm_storage_account.raw.primary_blob_endpoint
}

output "eventhub_namespace_fqdn" {
  value = "${azurerm_eventhub_namespace.main.name}.servicebus.windows.net"
}

output "key_vault_name" {
  value = azurerm_key_vault.main.name
}

output "key_vault_uri" {
  value = azurerm_key_vault.main.vault_uri
}

output "managed_identity_client_id" {
  value = azurerm_user_assigned_identity.ops.client_id
}

output "acr_name" {
  value = azurerm_container_registry.main.name
}

output "acr_login_server" {
  value = azurerm_container_registry.main.login_server
}

output "resolved_container_image" {
  value = local.resolved_container_image
}

output "dashboard_app_name" {
  value = azurerm_container_app.pipeline.name
}

output "eventhub_worker_app_name" {
  value = length(azurerm_container_app.eventhub_worker) > 0 ? azurerm_container_app.eventhub_worker[0].name : ""
}

output "dashboard_url" {
  value = "https://${azurerm_container_app.pipeline.ingress[0].fqdn}"
}
