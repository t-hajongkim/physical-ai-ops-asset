variable "project_name" {
  type    = string
  default = "phyaiops"
}

variable "env" {
  type    = string
  default = "staging"
}

variable "location" {
  type    = string
  default = "koreacentral"
}

variable "name_suffix" {
  type    = string
  default = "01"
}

variable "storage_replication_type" {
  type    = string
  default = "LRS"
}

variable "storage_container_name" {
  type    = string
  default = "physical-ai-ops"
}

variable "eventhub_sku" {
  type    = string
  default = "Basic"
}

variable "eventhub_name" {
  type    = string
  default = "physical-ai-ingest"
}

variable "min_replicas" {
  type    = number
  default = 0
}

variable "max_replicas" {
  type    = number
  default = 4
}

variable "container_image" {
  type    = string
  default = "ghcr.io/t-hajongkim/physical-ai-ops:latest"
}

variable "anthropic_key_secret_name" {
  type    = string
  default = "anthropic-api-key"
}
