variable "subscription_id" {
  description = "Target Azure subscription UUID."
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.subscription_id))
    error_message = "Use a subscription UUID."
  }
}

variable "cluster_name" {
  description = "AKS name and DNS prefix. The dedicated resource group adds -rg."
  type        = string
  default     = "loan-advisor-aks"
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,38}[a-z0-9]$", var.cluster_name))
    error_message = "Use 3–40 lowercase letters, digits or hyphens. Start with a letter and end with a letter or digit."
  }
}

variable "location" {
  description = "Azure region for the resource group and cluster."
  type        = string
  default     = "centralindia"
  nullable    = false
}

variable "node_vm_size" {
  description = "Linux system pool VM size available in the selected region."
  type        = string
  default     = "Standard_D4s_v5"
  nullable    = false
}

variable "min_nodes" {
  description = "Minimum Linux system pool capacity."
  type        = number
  default     = 2
  nullable    = false

  validation {
    condition     = floor(var.min_nodes) == var.min_nodes && var.min_nodes >= 1
    error_message = "min_nodes must be a positive integer."
  }
}

variable "max_nodes" {
  description = "Maximum Linux system pool capacity."
  type        = number
  default     = 6
  nullable    = false

  validation {
    condition     = floor(var.max_nodes) == var.max_nodes && var.max_nodes >= var.min_nodes && var.max_nodes <= 1000
    error_message = "max_nodes must be an integer between min_nodes and 1000."
  }
}
variable "registry_name" {
  description = "Globally unique ACR name. Null disables registry creation."
  type        = string
  default     = null
  validation {
    condition     = var.registry_name == null || can(regex("^[a-z0-9]{5,50}$", var.registry_name))
    error_message = "Use 5–50 lowercase letters or digits."
  }
}

variable "database" {
  description = "Optional private PostgreSQL Flexible Server with Entra, password or both. Set admin_login at creation for password access."
  type = object({
    name             = string
    admin_group_id   = optional(string)
    admin_group_name = optional(string)
    admin_login      = optional(string)
    password_version = optional(number, 1)
    network_cidr     = optional(string, "172.28.0.0/24")
    primary_zone     = optional(string, "1")
    standby_zone     = optional(string, "2")
    sku              = optional(string, "GP_Standard_D2ds_v5")
  })
  default = null
  validation {
    condition = var.database == null ? true : (
      (var.database.admin_group_id != null) == (var.database.admin_group_name != null) &&
      (var.database.admin_group_id != null || try(trimspace(var.database.admin_login) != "", false)) &&
      var.database.password_version >= 1 && floor(var.database.password_version) == var.database.password_version
    )
    error_message = "Provide both Entra group fields, admin_login, or both authentication methods. Use a positive integer password_version."
  }
  validation {
    condition = var.database == null ? true : (
      var.database.primary_zone != var.database.standby_zone &&
      can(cidrnetmask(var.database.network_cidr)) &&
      can(regex("^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$", var.database.name))
    )
    error_message = "Choose distinct zones, an IPv4 CIDR and a 3–63 character lowercase server name without leading or trailing hyphens."
  }
}

variable "database_admin_password" {
  description = "Inject via TF_VAR_database_admin_password when database.admin_login is configured. Increment database.password_version to rotate."
  type        = string
  sensitive   = true
  ephemeral   = true
  default     = null
  validation {
    condition     = try(var.database.admin_login, null) == null ? var.database_admin_password == null : can(regex("^.{8,128}$", var.database_admin_password))
    error_message = "Supply an 8–128 character Azure-compatible password only when database.admin_login is set."
  }
}

variable "enable_storage" {
  description = "Expose the AKS built-in Azure Files CSI class for dynamic PVC provisioning."
  type        = bool
  default     = false
  nullable    = false
}
