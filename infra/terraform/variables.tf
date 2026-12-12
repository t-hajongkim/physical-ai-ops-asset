variable "project_name" {
  type        = string
  default     = "phyaiops"
  description = "Short alphanumeric prefix used for Azure resource naming."
}

variable "env" {
  type        = string
  default     = "staging"
  description = "Deployment environment label (for example dev, staging, prod)."
}

variable "location" {
  type        = string
  default     = "koreacentral"
  description = "Azure region for all deployed resources."
}

variable "name_suffix" {
  type        = string
  default     = ""
  description = "Optional globally unique suffix for Storage, Key Vault, and ACR. Leave empty to auto-generate."
}

variable "storage_replication_type" {
  type        = string
  default     = "LRS"
  description = "Storage Account replication tier (LRS, ZRS, GRS)."
}

variable "storage_container_name" {
  type        = string
  default     = "physical-ai-ops"
  description = "Private Blob container name for raw files, videos, keyframes, and reports."
}

variable "acr_sku" {
  type        = string
  default     = "Basic"
  description = "Azure Container Registry SKU (Basic, Standard, Premium)."
}

variable "eventhub_sku" {
  type        = string
  default     = "Basic"
  description = "Event Hubs Namespace SKU (Basic, Standard)."
}

variable "eventhub_name" {
  type        = string
  default     = "physical-ai-ingest"
  description = "Event Hub name for IngestEvent streaming."
}

variable "eventhub_checkpoint_container_name" {
  type        = string
  default     = "eventhub-checkpoints"
  description = "Private Blob container storing Event Hubs consumer partition checkpoints."
}

variable "enable_dashboard_auth" {
  type        = bool
  default     = false
  description = "Enable Microsoft Entra ID Easy Auth on the dashboard Container App."
}

variable "dashboard_auth_client_id" {
  type        = string
  default     = ""
  description = "Entra ID App Registration client ID used when enable_dashboard_auth is true."
}

variable "dashboard_auth_client_secret_name" {
  type        = string
  default     = "dashboard-auth-client-secret"
  description = "Key Vault secret name storing the Entra ID App Registration client secret."
}

variable "dashboard_auth_tenant_id" {
  type        = string
  default     = ""
  description = "Optional Entra ID tenant ID override for Easy Auth. Defaults to the current Azure tenant."
}

variable "eventhub_partition_count" {
  type        = number
  default     = 2
  description = "Number of partitions for the ingest Event Hub."
}

variable "eventhub_message_retention" {
  type        = number
  default     = 1
  description = "Event Hub message retention in days."
}

variable "log_retention_days" {
  type        = number
  default     = 30
  description = "Log Analytics workspace retention in days."
}

variable "min_replicas" {
  type        = number
  default     = 1
  description = "Minimum replica count for the dashboard Container App."
}

variable "max_replicas" {
  type        = number
  default     = 4
  description = "Maximum replica count for the dashboard Container App."
}

variable "container_cpu" {
  type        = number
  default     = 0.5
  description = "vCPU allocation for the dashboard Container App."
}

variable "container_memory" {
  type        = string
  default     = "1Gi"
  description = "Memory allocation for the dashboard Container App."
}

variable "dashboard_external_ingress" {
  type        = bool
  default     = true
  description = "Set false to restrict the dashboard ingress to internal VNet traffic only."
}

variable "aca_internal_load_balancer_enabled" {
  type        = bool
  default     = false
  description = "Set true to deploy the Container Apps Environment with an internal-only load balancer."
}

variable "enable_eventhub_worker" {
  type        = bool
  default     = true
  description = "Deploy a dedicated Container App worker consuming Event Hubs batches."
}

variable "worker_min_replicas" {
  type        = number
  default     = 1
  description = "Minimum replica count for the Event Hubs worker Container App."
}

variable "worker_max_replicas" {
  type        = number
  default     = 4
  description = "Maximum replica count for the Event Hubs worker Container App."
}

variable "worker_cpu" {
  type        = number
  default     = 0.5
  description = "vCPU allocation for the Event Hubs worker Container App."
}

variable "worker_memory" {
  type        = string
  default     = "1Gi"
  description = "Memory allocation for the Event Hubs worker Container App."
}

variable "worker_diagnostics_mode" {
  type        = string
  default     = "opus"
  description = "Diagnostics adapter mode for EventHubWorker (opus or mock)."
}

variable "worker_model_config" {
  type        = string
  default     = "configs/models/opus_5_5.yaml"
  description = "Model YAML configuration path used by EventHubWorker."
}

variable "worker_prescription_config" {
  type        = string
  default     = "configs/prescriptions/arm.yaml"
  description = "Prescription YAML configuration path used by EventHubWorker."
}

variable "vnet_address_space" {
  type        = list(string)
  default     = ["10.40.0.0/16"]
  description = "VNet CIDR address space. Override in terraform.tfvars to avoid peering overlap."
}

variable "aca_subnet_prefix" {
  type        = string
  default     = "10.40.0.0/23"
  description = "Delegated subnet CIDR for Container Apps Environment (/23 or larger)."
}

variable "pe_subnet_prefix" {
  type        = string
  default     = "10.40.2.0/27"
  description = "Subnet CIDR for Storage and Key Vault Private Endpoints."
}

variable "container_image" {
  type        = string
  default     = ""
  description = "Optional full container image URI override. Leave empty to use the provisioned ACR."
}

variable "container_image_name" {
  type        = string
  default     = "physical-ai-ops"
  description = "Repository name inside the provisioned ACR when container_image is empty."
}

variable "container_image_tag" {
  type        = string
  default     = "latest"
  description = "Image tag inside the provisioned ACR when container_image is empty."
}

variable "anthropic_key_secret_name" {
  type        = string
  default     = "anthropic-api-key"
  description = "Key Vault secret name storing the Anthropic API key."
}
