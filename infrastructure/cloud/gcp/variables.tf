variable "project_id" {
  type        = string
  description = "Existing Google Cloud project ID."
  nullable    = false

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "Use a standard 6 to 30 character Google Cloud project ID."
  }
}

variable "region" {
  type     = string
  default  = "asia-south1"
  nullable = false

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "Specify a region such as asia-south1, not a zone."
  }
}

variable "cluster_name" {
  type     = string
  default  = "loan-advisor"
  nullable = false

  validation {
    condition     = can(regex("^[a-z]([a-z0-9-]{0,22}[a-z0-9])?$", var.cluster_name))
    error_message = "Use 1 to 24 lowercase letters, digits or hyphens, starting with a letter and ending with a letter or digit."
  }
}

variable "operator_cidr" {
  description = "Public IPv4 egress CIDR for kubectl operators. Prefer a single /32."
  type        = string
  nullable    = false

  validation {
    condition     = can(cidrnetmask(var.operator_cidr)) && can(regex("/(2[4-9]|3[0-2])$", var.operator_cidr))
    error_message = "Provide a narrow IPv4 CIDR (/24 through /32)."
  }
}

variable "min_nodes" {
  description = "Minimum Linux nodes across all zones."
  type        = number
  default     = 3
  nullable    = false

  validation {
    condition     = var.min_nodes >= 1 && floor(var.min_nodes) == var.min_nodes
    error_message = "min_nodes must be a positive integer."
  }
}

variable "max_nodes" {
  description = "Maximum Linux nodes across all zones."
  type        = number
  default     = 9
  nullable    = false

  validation {
    condition     = var.max_nodes >= var.min_nodes && floor(var.max_nodes) == var.max_nodes
    error_message = "max_nodes must be an integer at least as large as min_nodes."
  }
}

variable "enable_database" {
  type     = bool
  default  = false
  nullable = false
}

variable "database_tier" {
  description = "Dedicated-core Cloud SQL Enterprise tier for regional HA."
  type        = string
  default     = "db-custom-2-7680"
  nullable    = false
}

variable "enable_registry" {
  type     = bool
  default  = false
  nullable = false
}

variable "storage_bucket_name" {
  description = "Globally unique private GCS bucket name. Null disables object storage."
  type        = string
  default     = null
}
