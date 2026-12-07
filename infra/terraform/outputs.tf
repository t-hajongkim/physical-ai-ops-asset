output "resource_group_name" {
  value = azurerm_resource_group.main.name
}

output "storage_account_url" {
  value = azurerm_storage_account.datalake.primary_blob_endpoint
}

output "eventhub_namespace" {
  value = "${azurerm_eventhub_namespace.telemetry.name}.servicebus.windows.net"
}
