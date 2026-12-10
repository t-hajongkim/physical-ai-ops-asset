output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "storage_account_blob_endpoint" {
  value = azurerm_storage_account.raw.primary_blob_endpoint
}

output "eventhub_namespace_fqdn" {
  value = "${azurerm_eventhub_namespace.main.name}.servicebus.windows.net"
}

output "key_vault_uri" {
  value = azurerm_key_vault.main.vault_uri
}

output "managed_identity_client_id" {
  value = azurerm_user_assigned_identity.ops.client_id
}

output "dashboard_url" {
  value = "https://${azurerm_container_app.pipeline.ingress[0].fqdn}"
}
