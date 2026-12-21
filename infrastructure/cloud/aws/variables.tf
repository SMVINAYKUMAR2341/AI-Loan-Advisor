variable "region" {
  type = string
  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]+$", var.region))
    error_message = "Use an AWS region such as ap-south-1."
  }
}

variable "cluster_name" {
  type    = string
  default = "loan-advisor"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,38}$", var.cluster_name))
    error_message = "Use up to 39 lowercase letters, digits or hyphens starting with a letter."
  }
}

variable "private_subnet_ids" {
  type = set(string)
  validation {
    condition     = length(var.private_subnet_ids) >= 2
    error_message = "Provide private subnets in at least two availability zones."
  }
}

variable "operator_security_group_id" {
  type        = string
  description = "Security group attached to the private Terraform runner and kubectl hosts."
}

variable "operator_role_arn" {
  type        = string
  description = "IAM role used by Terraform and AWS CLI for cluster administration."
  validation {
    condition     = can(regex("^arn:aws:iam::[0-9]{12}:role/.+$", var.operator_role_arn))
    error_message = "Provide a commercial AWS IAM role ARN, not an STS session."
  }
}

variable "min_nodes" {
  type    = number
  default = 2
  validation {
    condition     = var.min_nodes >= 1 && floor(var.min_nodes) == var.min_nodes
    error_message = "At least one whole worker is needed for the autoscaler."
  }
}

variable "max_nodes" {
  type    = number
  default = 6
  validation {
    condition     = var.max_nodes >= var.min_nodes && floor(var.max_nodes) == var.max_nodes
    error_message = "max_nodes must be a whole number at least min_nodes."
  }
}
